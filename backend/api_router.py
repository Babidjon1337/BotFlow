import asyncio
import json
import io
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
import uuid
from uuid import UUID
from html import escape
from typing import Literal


from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, SecretStr, model_validator
import httpx
from loggers import logger
from config import (
    ADMIN_TELEGRAM_IDS,
    ALLOW_INSECURE_DEV_AUTH,
    BILLING_ENABLED,
    SECRET_KEY,
    TG_WEBHOOK_URL,
    WEBHOOK_URL,
)
from services.security import crypto
from services.telegram_auth import TelegramAuthError, TelegramUser, validate_init_data
from services.event_bus import event_bus
from database.models import AdminAuditLog, BotConfig
from database.requests.bot_rq import (
    AdminTelegramConnectionConflict,
    BotCashierHistoryConflict,
    bot_has_cashier_history,
    get_bot_by_id,
    get_bot_by_tg_id,
    create_user_if_not_exists,
    get_user_by_tg_id,
    get_user_bots,
    get_bot_subscription,
    get_user_bot_subscriptions,
    set_bot_subscription_auto_renew,
    create_bot_config,
    update_bot_config,
    delete_bot_config,
    set_bot_status,
    set_bot_lifecycle_state,
    assign_lifetime_license,
    apply_available_free_slot_to_bot,
    update_bot_funnel,
    set_media_sync_done,
    save_admin_telegram_connection,
)
from database.requests.max_bot_rq import get_max_bot_connection
from database.requests.user_rq import (
    reset_bot_crm,
    get_lead,
    get_leads_by_bot_id,
    update_user_notification_settings,
)
from database.requests.broadcast_rq import (
    cancel_broadcast,
    create_broadcast,
    get_audience_summary,
    get_broadcast,
    list_audience_leads,
    list_broadcasts,
    requeue_failed_recipients,
)
from database.requests.client_payment_rq import (
    BotCardPaymentStats,
    ClientPaymentDeliveryRetryError,
    empty_bot_card_revenue,
    get_chart_data,
    get_bot_overview_stats,
    get_bulk_client_payment_stats,
    requeue_client_payment_delivery,
)
from database.requests.billing_rq import cancel_subscription_auto_renew
from database.requests.gateway_rq import (
    create_gateway_connection,
    list_gateway_connections,
)
from database.requests.connected_chat_rq import (
    list_connected_chats,
    delete_connected_chat,
)
from database.requests.tariff_rq import (
    create_tariff,
    get_tariff_by_id,
    list_tariffs_by_bot_id,
    update_tariff,
    delete_tariff,
    get_tariff_paying_lead_counts,
    get_tariff_summary_stats,
)
from services.funnel_tariff_sync import (
    sync_tariff_to_funnel,
    remove_tariff_from_funnel,
    sync_funnel_tariffs_to_db,
    hydrate_funnel_tariffs,
)
from database.requests.admin_rq import (
    get_admin_overview,
    get_admin_user_detail,
    list_admin_audit_log,
    list_admin_bots,
    list_admin_operations,
    list_admin_saas_payments,
    list_admin_users,
    write_admin_audit_log,
    AdminMutationError,
    AdminBotLifecycleError,
    _admin_bot_payload,
    create_admin_owner_bot,
    delete_unencumbered_bot,
    change_admin_user_lifetime_licenses,
    disable_admin_user_auto_renew,
    extend_admin_user_pro,
    set_admin_user_access,
    grant_admin_bot_subscription,
    revoke_admin_bot_subscription,
    grant_admin_user_bot_subscription,
    grant_admin_user_vip,
    revoke_admin_user_vip,
)
from schemas.api_schemas import (
    BotCreateApiRequest,
    BotUpdateApiRequest,
    GatewayConnectionCreateRequest,
    BotApiResponse,
    BotRevenueDayResponse,
    BillingCheckoutRequest,
    BillingCancelRequest,
    BillingAutoRenewRequest,
    BillingActivateBotRequest,
    BillingCheckoutResponse,
    NotificationSettingsRequest,
    AdminLifetimeLicenseRequest,
    AdminProExtensionRequest,
    AdminUserVipRequest,
    AdminUserAccessRequest,
    AdminBotActionRequest,
    AdminBotCreateRequest,
    AdminBotDeleteRequest,
    AdminBotSubscriptionRequest,
    AdminUserGrantBotRequest,
    ManualInvoiceRequest,
    ChatDeliveryVerifyRequest,
    FunnelApiResponse,
    FunnelUpdateApiRequest,
    LeadApiResponse,
    AudienceSummaryResponse,
    AudienceListResponse,
    BroadcastApiResponse,
    BroadcastCreateRequest,
    BroadcastListResponse,
    TariffApiResponse,
    TariffCreateRequest,
    TariffFileUploadResponse,
    TariffListResponse,
    TariffStatsResponse,
    TariffUpdateRequest,
)
from services.saas_billing import BillingError, PRODUCTS, create_checkout, create_card_binding, create_recurring_payment
from services.entitlements import (
    available_lifetime_licenses,
    is_pro_active,
    is_user_vip,
)
from services.funnel_readiness import evaluate_funnel_readiness, format_readiness_errors
from services.billing_cards import cards, card_id, card_list, save_cards, add_primary, valid_email
from services.bot_lifecycle import BotLifecycleService
from services.bot_entitlement import BotEntitlementService
from services.bot_pricing import (
    BASE_SCENARIO_TYPE,
    BotPricingService,
    UnsupportedPlatformError,
    UnsupportedScenarioError,
)
from services.payment_link import validate_payment_credentials
from services.payment_fulfillment import process_client_payment_fulfillment
from services.chat_access import ChatAccessError, verify_chat_delivery
from services.messenger_urls import bot_link

AUTH_ERROR_TRANSLATIONS = {
    "Telegram init data is required": "Требуется авторизация через Telegram.",
    "Server Telegram token is not configured": "Сервер Telegram временно не настроен.",
    "Telegram init data signature is missing": "Подпись данных Telegram отсутствует.",
    "Telegram init data signature is invalid": "Недействительная подпись данных Telegram.",
    "Telegram init data auth date is invalid": "Некорректное время авторизации Telegram.",
    "Telegram init data has expired": "Сессия авторизации Telegram истекла. Откройте приложение заново.",
    "Telegram user data is invalid": "Некорректные данные пользователя Telegram.",
}

api_router = APIRouter()

# Медиа рассылок не принадлежит узлам воронки: у него отдельный node_id-маркер,
# по которому upload не ищет блок в funnel_schema.
BROADCAST_MEDIA_NODE_ID = "broadcast"

# Telegram does not send chat_member updates by default. They are required to
# recognise that the buyer joined through their one-use paid invite.
CLIENT_BOT_ALLOWED_UPDATES = [
    "message",
    "callback_query",
    "channel_post",
    "chat_member",
    "chat_join_request",
    "my_chat_member",
]


def _validate_installments(provider: str | None, enabled: bool) -> None:
    if enabled and (provider or "").casefold() != "yookassa":
        raise HTTPException(
            status_code=422,
            detail="Рассрочка сейчас поддерживается только для ЮKassa.",
        )


async def _tariffs_for_bot(bot) -> list:
    if "tariffs" in getattr(bot, "__dict__", {}) and bot.__dict__["tariffs"] is not None:
        try:
            return list(bot.__dict__["tariffs"])
        except Exception:
            pass
    if hasattr(bot, "id") and isinstance(bot.id, int):
        try:
            return await list_tariffs_by_bot_id(bot.id)
        except Exception:
            return []
    return []


def _check_platform(bot, body) -> None:
    """A client may echo the saved messenger but can never choose a new one."""
    if "platform" in body.model_fields_set and body.platform != getattr(bot, "platform", "telegram"):
        raise HTTPException(409, "Мессенджер изменить нельзя. Создайте отдельного бота.")


def _quote_for_bot(bot):
    scenario_type = getattr(bot, "scenario_type", None) or BASE_SCENARIO_TYPE
    try:
        return bot_pricing_service.quote(scenario_type, {getattr(bot, "platform", "telegram")})
    except (UnsupportedScenarioError, UnsupportedPlatformError) as exc:
        raise HTTPException(400, "Этот сценарий или мессенджер пока недоступен для оплаты.") from exc


async def _missing_max_connection(bot) -> bool:
    # MAX can now be chosen before a token has been verified.
    return getattr(bot, "platform", None) == "max" and await get_max_bot_connection(bot.id) is None


async def _readiness_for_bot(bot) -> tuple[bool, list[str]]:
    """Return the only publishability decision used by API endpoints."""
    connected_chats = await list_connected_chats(bot.id)
    bot_tariffs = await _tariffs_for_bot(bot)
    readiness = evaluate_funnel_readiness(
        bot.funnel_schema,
        has_payment_provider=bool(bot.payment_provider),
        has_payment_credentials=bool(bot.payment_creds_enc),
        connected_chat_ids={chat.chat_id for chat in connected_chats},
        bot_tariffs=bot_tariffs,
        platform=getattr(bot, "platform", "telegram"),
    )
    if await _missing_max_connection(bot):
        return False, ["Подключите бота MAX в разделе «Интеграции».", *readiness.reasons]
    return readiness.is_ready, list(readiness.reasons)


def _readiness_reason_details(reasons: list[str]) -> list[dict[str, str]]:
    """Add stable machine codes without changing legacy user-facing reasons."""
    codes = (
        ("Подключите бота MAX", "messenger_missing"),
        ("Сохраните воронку", "funnel_format_invalid"),
        ("Добавьте блок", "required_node_missing"),
        ("Заполните текст", "message_content_missing"),
        ("Заполните кнопку", "button_missing"),
        ("платёжную систему", "payment_provider_missing"),
        ("реквизиты платёжной системы", "payment_credentials_missing"),
        ("тариф", "tariff_invalid"),
    )
    return [
        {
            "code": next(
                (code for phrase, code in codes if phrase in reason),
                "configuration_invalid",
            ),
            "message": reason,
        }
        for reason in reasons
    ]


async def _connected_chat_ids_for_bot(bot) -> set[str]:
    connected_chats = await list_connected_chats(bot.id)
    return {chat.chat_id for chat in connected_chats}


bot_lifecycle_service = BotLifecycleService(
    connected_chat_ids_for=_connected_chat_ids_for_bot,
    tariffs_for=_tariffs_for_bot,
)
bot_pricing_service = BotPricingService()
bot_entitlement_service = BotEntitlementService()


async def _install_client_bot_webhook(bot, request) -> None:
    """Install the fixed client-bot webhook without exposing its token."""
    if getattr(bot, "platform", None) == "max":
        from services.max_access import max_client
        try:
            api = await max_client(bot.id)
            await api.get_me()
        except Exception as exc:
            raise HTTPException(502, "Проверьте подключение MAX.") from exc
        return
    try:
        token = crypto.decrypt(bot.bot_token_enc)
        from aiogram import Bot

        telegram_bot = Bot(token=token, session=request.app.state.session)
        await telegram_bot.set_webhook(
            url=f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot.id}",
            secret_token=SECRET_KEY,
            drop_pending_updates=True,
            allowed_updates=CLIENT_BOT_ALLOWED_UPDATES,
        )
    except Exception as exc:
        logger.warning("Не удалось установить webhook для бота %s: %s", bot.id, exc)
        raise HTTPException(
            status_code=502,
            detail="Telegram не подтвердил webhook бота. Проверьте токен и повторите попытку.",
        ) from exc


async def _remove_client_bot_webhook(bot, request) -> None:
    """Remove the client-bot webhook before reporting the bot as stopped."""
    if getattr(bot, "platform", None) == "max":
        # MAX still delivers group membership changes while sales are paused.
        return
    try:
        token = crypto.decrypt(bot.bot_token_enc)
        from aiogram import Bot

        telegram_bot = Bot(token=token, session=request.app.state.session)
        await telegram_bot.delete_webhook()
    except Exception as exc:
        logger.warning("Не удалось удалить webhook для бота %s: %s", bot.id, exc)
        raise HTTPException(
            status_code=502,
            detail="Telegram не подтвердил остановку бота. Повторите попытку.",
        ) from exc


async def _toggle_client_bot(
    bot,
    request: Request,
    *,
    action: str,
    allow_admin_entitlement_bypass: bool,
) -> dict:
    """Apply the one shared start/stop policy for owners and administrators."""
    new_status = (
        "active" if action in ["start", "active", "activate", "true", "1"] else "draft"
    )

    if new_status == "active" and await _missing_max_connection(bot):
        raise HTTPException(409, "Подключите бота MAX в разделе «Интеграции».")

    dedicated_subscription = (
        await get_bot_subscription(bot.id) if new_status == "active" else None
    )

    has_unconfigured_payments = False
    if new_status == "active":
        bot_tariffs = await _tariffs_for_bot(bot)
        auto_paid_tariffs = [
            t
            for t in bot_tariffs
            if t.is_active
            and t.sales_mode in {"auto", "hybrid"}
            and float(getattr(t, "price", 0) or 0) > 0
        ]
        if auto_paid_tariffs and (not bot.payment_provider or not bot.payment_creds_enc):
            has_unconfigured_payments = True

        is_vip = is_pro_active(bot.owner)
        if is_vip or allow_admin_entitlement_bypass or bot.has_lifetime_license:
            # VIP owners and platform admins can publish any bot without per-bot payment
            pass
        elif dedicated_subscription is not None:
            if not bot_entitlement_service.can_publish(dedicated_subscription):
                raise HTTPException(
                    status_code=403,
                    detail="Подписка этого бота неактивна или закончилась.",
                )
        else:
            owner_bots = await get_user_bots(bot.owner_id)
            if not bot.has_lifetime_license:
                available = available_lifetime_licenses(bot.owner, owner_bots)
                if available <= 0:
                    raise HTTPException(
                        status_code=403,
                        detail="Чтобы запустить этого бота, оплатите его подписку или используйте бесплатный доступ.",
                    )
                bot = await assign_lifetime_license(bot.id) or bot

    try:
        if new_status == "active":
            await bot_lifecycle_service.transition(bot, "published")
        else:
            await bot_lifecycle_service.transition(bot, "paused", reason="manual")
    except ValueError as exc:
        msg = str(exc)
        if "Bot is not ready for this lifecycle transition: " in msg:
            raw_reasons = msg.split(
                "Bot is not ready for this lifecycle transition: ", 1
            )[1]
            reasons = [r.strip() for r in raw_reasons.split(";") if r.strip()]
            user_msg = format_readiness_errors(reasons)
        elif "Cannot transition archived or incompatible bot" in msg:
            if "archived" in msg:
                user_msg = "Нельзя запустить архивированного бота."
            else:
                user_msg = "Заполните сценарий перед запуском бота."
        elif "Unknown lifecycle status" in msg:
            user_msg = "Некорректный статус бота."
        else:
            user_msg = "Нельзя запустить бота: " + msg
        raise HTTPException(status_code=422, detail=user_msg) from exc

    if new_status == "active":
        await _install_client_bot_webhook(bot, request)
    else:
        await _remove_client_bot_webhook(bot, request)

    updated_bot = await set_bot_lifecycle_state(
        bot.id, bot.lifecycle_status, bot.pause_reason
    )
    if not updated_bot:
        raise HTTPException(status_code=404, detail="Бот не найден")
    try:
        from services.event_bus import event_bus

        owner_tg = getattr(getattr(bot, "owner", None), "telegram_id", None)
        if owner_tg:
            event_bus.publish_user(
                owner_tg,
                "bot:status_changed",
                {
                    "botId": bot.id,
                    "status": updated_bot.status,
                    "lifecycleStatus": updated_bot.lifecycle_status,
                    "pauseReason": updated_bot.pause_reason,
                },
            )
    except Exception as exc:
        logger.warning("SSE: ошибка отправки статуса бота: %s", exc)
    bot_url = f"https://t.me/{updated_bot.username}" if updated_bot.username else None
    webhook_url = f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{updated_bot.id}"
    if getattr(updated_bot, "platform", None) == "max":
        bot_url = f"https://max.ru/{updated_bot.username.lstrip('@')}" if updated_bot.username else None
        webhook_url = f"{WEBHOOK_URL.rstrip('/')}/webhook/max/{updated_bot.id}"
    warning = None
    if new_status == "active" and has_unconfigured_payments:
        warning = "Касса не подключена: платные тарифы работают в демо-режиме (кнопки оплаты будут тестовыми заглушками)."
    return {
        "status": "ok",
        "message": f"Бот {'запущен' if new_status == 'active' else 'остановлен'}",
        "botStatus": new_status,
        "webhookUrl": webhook_url if new_status == "active" else None,
        "botUrl": bot_url,
        "warning": warning,
    }


def normalize_payment_credentials(provider: str | None, creds: dict | None) -> dict:
    if not creds:
        return {}
    raw = {
        str(k): v.strip() if isinstance(v, str) else v
        for k, v in creds.items()
        if v is not None and (not isinstance(v, str) or v.strip())
    }
    p = (provider or "").lower()
    normalized: dict[str, Any] = {}
    if p == "yookassa":
        shop_id = raw.get("shop_id") or raw.get("shopId")
        secret_key = raw.get("secret_key") or raw.get("secretKey") or raw.get("api_key")
        if shop_id:
            val = str(shop_id).strip()
            normalized["shop_id"] = val
            normalized["shopId"] = val
        if secret_key:
            val = str(secret_key).strip()
            normalized["secret_key"] = val
            normalized["secretKey"] = val
    elif p == "robokassa":
        login = raw.get("merchant_login") or raw.get("login") or raw.get("MerchantLogin")
        pass1 = raw.get("password_1") or raw.get("password1") or raw.get("pass1")
        pass2 = raw.get("password_2") or raw.get("password2") or raw.get("pass2")
        hash_algo = raw.get("hash_algorithm") or raw.get("hashAlgorithm") or "md5"
        is_test = raw.get("is_test", raw.get("isTest", True))
        if login:
            val = str(login).strip()
            normalized["merchant_login"] = val
            normalized["login"] = val
        if pass1:
            val = str(pass1).strip()
            normalized["password_1"] = val
            normalized["password1"] = val
        if pass2:
            val = str(pass2).strip()
            normalized["password_2"] = val
            normalized["password2"] = val
        normalized["hash_algorithm"] = str(hash_algo).strip()
        normalized["is_test"] = is_test
    elif p == "prodamus":
        domain = raw.get("domain") or raw.get("subdomain") or raw.get("url")
        api_key = raw.get("api_key") or raw.get("secret_key") or raw.get("secretKey") or raw.get("token")
        if domain:
            clean_domain = str(domain).strip().removeprefix("https://").removeprefix("http://").rstrip("/")
            normalized["domain"] = clean_domain
        if api_key:
            normalized["api_key"] = str(api_key).strip()
    else:
        normalized = raw
    return normalized


def _merged_payment_credentials(
    bot, incoming: dict | None, provider_changed: bool, provider: str | None = None
) -> dict:
    """Apply partial or full credential changes without ever returning secrets to the client."""
    effective_provider = (provider or getattr(bot, "payment_provider", None) or "").lower()
    incoming_norm = normalize_payment_credentials(effective_provider, incoming)

    if provider_changed or not getattr(bot, "payment_creds_enc", None):
        return incoming_norm

    # If incoming provides all essential credentials for the provider, replace completely so old keys never shadow!
    if effective_provider == "yookassa" and "shop_id" in incoming_norm and "secret_key" in incoming_norm:
        return incoming_norm
    if effective_provider == "prodamus" and "domain" in incoming_norm and "api_key" in incoming_norm:
        return incoming_norm
    if effective_provider == "robokassa" and "merchant_login" in incoming_norm and "password_1" in incoming_norm:
        existing = {}
        try:
            raw = json.loads(crypto.decrypt(bot.payment_creds_enc))
            existing = normalize_payment_credentials(effective_provider, raw)
        except Exception:
            pass
        return {**existing, **incoming_norm}

    # Partial merge fallback:
    existing = {}
    try:
        raw = json.loads(crypto.decrypt(bot.payment_creds_enc))
        existing = normalize_payment_credentials(effective_provider, raw)
    except Exception:
        logger.warning("Не удалось прочитать сохранённые реквизиты бота %s", bot.id)
    return {**existing, **incoming_norm}


def _subscription_status(user) -> str:
    return (
        "active"
        if is_pro_active(user)
        else ("expired" if user.subscription_ends_at else "none")
    )


def _user_payload(user, telegram_id: int) -> dict:
    return {
        "telegram_id": telegram_id,
        "subscription_status": _subscription_status(user),
        "subscription_until": (
            user.subscription_ends_at.isoformat() if user.subscription_ends_at else None
        ),
        "slots_bought": user.lifetime_slots,
        "subscription_auto_renew": user.subscription_auto_renew,
        "has_saved_payment_method": bool(user.subscription_payment_method_enc),
        "payment_method_title": user.subscription_payment_method_title,
        "subscription_retry_count": user.subscription_retry_count,
        "billing_enabled": BILLING_ENABLED,
        "email": user.email,
        "email_receipts_enabled": user.email_receipts_enabled,
        "email_billing_notifications_enabled": user.email_billing_notifications_enabled,
        "is_admin": telegram_id in ADMIN_TELEGRAM_IDS,
    }


def _get_development_user(request: Request) -> TelegramUser | None:
    """Return an explicitly enabled local-development identity, if any."""
    if not ALLOW_INSECURE_DEV_AUTH:
        return None

    telegram_id = (
        request.headers.get("X-Telegram-Id")
        or request.headers.get("X-User-Id")
        or request.query_params.get("telegram_id")
        or request.query_params.get("user_id")
    )
    if not telegram_id:
        return None
    try:
        return TelegramUser(telegram_id=int(telegram_id))
    except ValueError:
        return None


async def get_current_user(request: Request) -> TelegramUser:
    """Resolve an authenticated Telegram user for dashboard API requests with request-scoped caching."""
    state = getattr(request, "state", None)
    if state is not None:
        cached = getattr(state, "current_user", None)
        if cached is not None:
            return cached

    init_data = (
        request.headers.get("X-Telegram-Init-Data")
        or request.query_params.get("init_data")
        or request.query_params.get("initData")
    )
    if not init_data and request.method in ("POST", "PUT", "PATCH"):
        try:
            body = await request.json()
            if isinstance(body, dict):
                init_data = body.get("init_data") or body.get("initData")
        except Exception:
            pass
    if init_data:
        try:
            telegram_user = validate_init_data(init_data)
        except TelegramAuthError as exc:
            msg = AUTH_ERROR_TRANSLATIONS.get(
                str(exc),
                "Ошибка авторизации через Telegram. Откройте приложение заново.",
            )
            raise HTTPException(status_code=401, detail=msg) from exc
        await _ensure_account_is_active(telegram_user.telegram_id, request=request)
        if state is not None:
            state.current_user = telegram_user
        return telegram_user

    development_user = _get_development_user(request)
    if development_user:
        await _ensure_account_is_active(development_user.telegram_id, request=request)
        if state is not None:
            state.current_user = development_user
        return development_user

    raise HTTPException(status_code=401, detail="Требуется авторизация через Telegram.")


async def _ensure_account_is_active(
    telegram_id: int, request: Request | None = None
) -> None:
    """Reject a paused SaaS account across all authenticated Mini App routes."""
    account = await get_user_by_tg_id(telegram_id)
    if account and account.is_disabled:
        raise HTTPException(
            status_code=403,
            detail="Доступ к BotFlow временно ограничен. Свяжитесь с поддержкой.",
        )
    if request is not None and account is not None:
        state = getattr(request, "state", None)
        if state is not None:
            state.db_user = account


async def get_current_admin(request: Request) -> TelegramUser:
    """Resolve a Telegram identity and enforce the server-side admin allowlist."""
    current_user = await get_current_user(request)
    if current_user.telegram_id not in ADMIN_TELEGRAM_IDS:
        raise HTTPException(
            status_code=403, detail="Требуются права администратора платформы."
        )
    return current_user


async def get_owned_bot(bot_id: int, request: Request):
    """Load a bot only when it belongs to the authenticated dashboard user, or caller is admin."""
    current_user = await get_current_user(request)
    state = getattr(request, "state", None)
    user = getattr(state, "db_user", None) if state is not None else None
    if user is None:
        user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
        if state is not None:
            state.db_user = user
    bot = await get_bot_by_id(bot_id)
    if not bot:
        raise HTTPException(status_code=404, detail="Бот не найден")
    if bot.owner_id != user.id and current_user.telegram_id not in ADMIN_TELEGRAM_IDS:
        raise HTTPException(status_code=404, detail="Бот не найден")
    return bot


async def get_scoped_admin_bot(user_id: int, bot_id: int, request: Request) -> tuple[TelegramUser, BotConfig]:
    """Authorize a platform administrator operating on one explicitly selected owner's bot."""
    admin = await get_current_admin(request)
    bot = await get_bot_by_id(bot_id)
    if bot is None or bot.owner_id != user_id:
        raise HTTPException(404, "Бот не найден у этого владельца.")
    if bot.status == "archived":
        raise HTTPException(409, "Бот находится в архиве. Его интеграции не меняются.")
    return admin, bot


def _fill_bot_card_stats(response: BotApiResponse, stats: BotCardPaymentStats) -> None:
    response.sales = stats.sales
    response.revenue = float(stats.revenue)
    if stats.revenue_7d is not None:
        response.revenue_7d = [
            BotRevenueDayResponse(date=point.date, revenue_minor=point.revenue_minor)
            for point in stats.revenue_7d
        ]


@api_router.post("/api/auth")
async def auth_user(request: Request, body: dict = None):
    body = body or {}
    init_data = body.get("init_data") or body.get("initData")
    if init_data:
        try:
            telegram_user = validate_init_data(init_data)
        except TelegramAuthError as exc:
            msg = AUTH_ERROR_TRANSLATIONS.get(
                str(exc),
                "Ошибка авторизации через Telegram. Откройте приложение заново.",
            )
            raise HTTPException(status_code=401, detail=msg) from exc
    else:
        development_user = _get_development_user(request)
        if not development_user:
            raise HTTPException(
                status_code=401,
                detail="Требуется авторизация через Telegram. Откройте приложение из Telegram.",
            )
        telegram_user = development_user

    await _ensure_account_is_active(telegram_user.telegram_id, request=request)
    user = await create_user_if_not_exists(
        telegram_id=telegram_user.telegram_id,
        username=telegram_user.username,
        refresh_username=True,
    )
    state = getattr(request, "state", None)
    if state is not None:
        state.db_user = user
        state.current_user = telegram_user

    bots = await get_user_bots(owner_id=user.id)
    bot_ids = [b.id for b in bots]
    payment_stats = await get_bulk_client_payment_stats(bot_ids)

    bots_resp = []
    for b in bots:
        resp = BotApiResponse.from_orm_bot(b, TG_WEBHOOK_URL, WEBHOOK_URL)
        _fill_bot_card_stats(resp, payment_stats[b.id])
        bots_resp.append(resp)

    return {
        "status": "ok",
        "user": _user_payload(user, telegram_user.telegram_id),
        "bots": [b.model_dump(by_alias=True) for b in bots_resp],
    }


@api_router.get("/api/admin/overview")
async def get_admin_overview_endpoint(request: Request):
    """Return truthful, platform-wide operational metrics to administrators only."""
    await get_current_admin(request)
    return await get_admin_overview()


@api_router.get("/api/admin/users")
async def get_admin_users_endpoint(
    request: Request,
    query: str | None = Query(default=None, max_length=255),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
):
    """List bot owners for support without returning secret or payment credentials."""
    await get_current_admin(request)
    users, total = await list_admin_users(
        query=query,
        page=page,
        limit=limit,
        protected_admin_telegram_ids=ADMIN_TELEGRAM_IDS,
    )
    return {"users": users, "total": total, "page": page, "limit": limit}


@api_router.get("/api/admin/users/{user_id}")
async def get_admin_user_detail_endpoint(user_id: int, request: Request):
    """Open a support-safe owner profile with only that owner's bots."""
    await get_current_admin(request)
    detail = await get_admin_user_detail(
        user_id=user_id,
        protected_admin_telegram_ids=ADMIN_TELEGRAM_IDS,
    )
    if not detail:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return detail


@api_router.post("/api/admin/users/{user_id}/access")
async def update_admin_user_access_endpoint(
    user_id: int, request: Request, body: AdminUserAccessRequest
):
    """Pause/restore Mini App access and optionally stop the owner's active bots."""
    admin = await get_current_admin(request)
    try:
        return await set_admin_user_access(
            user_id=user_id,
            disabled=body.disabled,
            stop_active_bots=body.stop_active_bots,
            actor_telegram_id=admin.telegram_id,
            protected_admin_telegram_ids=ADMIN_TELEGRAM_IDS,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.post("/api/admin/users/{user_id}/lifetime-licenses")
async def change_admin_user_lifetime_licenses_endpoint(
    user_id: int, request: Request, body: AdminLifetimeLicenseRequest
):
    """Adjust available permanent-license capacity without detaching existing bots."""
    admin = await get_current_admin(request)
    try:
        return await change_admin_user_lifetime_licenses(
            user_id=user_id,
            direction=body.direction,
            quantity=body.quantity,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.post("/api/admin/users/{user_id}/pro")
async def extend_admin_user_pro_endpoint(
    user_id: int, request: Request, body: AdminProExtensionRequest
):
    """Extend a user's PRO expiry from the later of now or their current expiry."""
    admin = await get_current_admin(request)
    try:
        return await extend_admin_user_pro(
            user_id=user_id,
            days=body.days,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.post("/api/admin/users/{user_id}/vip")
async def update_admin_user_vip_endpoint(
    user_id: int, request: Request, body: AdminUserVipRequest
):
    """Grant or revoke global VIP status for an owner."""
    admin = await get_current_admin(request)
    try:
        if body.action == "revoke":
            return await revoke_admin_user_vip(
                user_id=user_id,
                actor_telegram_id=admin.telegram_id,
            )
        else:
            return await grant_admin_user_vip(
                user_id=user_id,
                days=body.days,
                is_permanent=body.is_permanent,
                actor_telegram_id=admin.telegram_id,
            )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.post("/api/admin/users/{user_id}/cancel-auto-renew")
async def disable_admin_user_auto_renew_endpoint(user_id: int, request: Request):
    """Disable only future automatic payments; the paid PRO period stays unchanged."""
    admin = await get_current_admin(request)
    try:
        return await disable_admin_user_auto_renew(
            user_id=user_id,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.post("/api/admin/users/{user_id}/grant-bot-subscription")
async def grant_admin_user_bot_subscription_endpoint(
    user_id: int, request: Request, body: AdminUserGrantBotRequest
):
    """Grant free subscription time or lifetime license to a bot owned by user."""
    admin = await get_current_admin(request)
    try:
        return await grant_admin_user_bot_subscription(
            user_id=user_id,
            bot_id=body.bot_id,
            duration_days=body.days,
            is_lifetime=body.is_lifetime,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.post("/api/admin/users/{user_id}/bots", status_code=201)
async def admin_create_owner_bot_endpoint(user_id: int, request: Request, body: AdminBotCreateRequest):
    admin = await get_current_admin(request)
    try:
        bot, owner_telegram_id = await create_admin_owner_bot(
            owner_id=user_id, display_name=body.display_name, platform=body.platform,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminBotLifecycleError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return _admin_bot_payload(bot, owner_telegram_id)


async def _detach_botflow_webhook_for_removal(bot, max_connection, request: Request) -> None:
    """Remove only this BotFlow URL; never erase an external integration."""
    try:
        if bot.platform == "max" and max_connection is not None:
            from services.max_api import MaxAPI, MaxAPIError

            api = MaxAPI(crypto.decrypt(max_connection.token_enc), timeout=5.0)
            try:
                await api.delete_webhook(f"{WEBHOOK_URL.rstrip('/')}/webhook/max/{bot.id}")
            except MaxAPIError as exc:
                if exc.status_code != 404:
                    raise
        elif bot.platform == "telegram" and bot.bot_token_enc:
            from aiogram import Bot

            shared_session = request.app.state.session
            telegram = Bot(token=crypto.decrypt(bot.bot_token_enc), session=shared_session)

            async def detach():
                active = await telegram.get_webhook_info()
                target = f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot.id}"
                if active.url == target and not await telegram.delete_webhook():
                    raise RuntimeError("Messenger did not confirm removal")

            try:
                await asyncio.wait_for(detach(), timeout=6)
            finally:
                if shared_session is None:
                    await telegram.session.close()
    except Exception as exc:
        logger.warning("Не удалось отключить вебхук удаляемого бота %s: %s", bot.id, type(exc).__name__)
        raise HTTPException(502, "Не удалось отключить вебхук этого бота. Бот не удалён.") from exc


async def _delete_scoped_bot(
    bot_id: int, owner_id: int, request: Request, actor_telegram_id: int | None,
) -> dict:
    async def detach(bot, connection):
        await _detach_botflow_webhook_for_removal(bot, connection, request)

    try:
        offer_slug = await delete_unencumbered_bot(
            owner_id=owner_id, bot_id=bot_id, actor_telegram_id=actor_telegram_id, detach_webhook=detach,
        )
    except AdminBotLifecycleError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    event_bus.invalidate_bot_owner_cache(bot_id)
    if offer_slug:
        from services.offer_document import cache_drop
        cache_drop(offer_slug)
    return {"status": "ok", "botId": bot_id, "message": "Бот удалён из BotFlow."}


@api_router.post("/api/admin/users/{user_id}/bots/{bot_id}/delete")
async def admin_delete_owner_bot_endpoint(
    user_id: int, bot_id: int, request: Request, body: AdminBotDeleteRequest,
):
    admin = await get_current_admin(request)
    if body.confirm_bot_id != bot_id:
        raise HTTPException(409, "Не совпал номер подтверждения. Откройте карточку нужного бота.")
    return await _delete_scoped_bot(bot_id, user_id, request, admin.telegram_id)


@api_router.get("/api/admin/bots")
async def get_admin_bots_endpoint(
    request: Request,
    query: str | None = Query(default=None, max_length=255),
    status: str | None = Query(default=None, pattern="^(draft|active|archived)$"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
):
    """List operational bot metadata for administrators only."""
    await get_current_admin(request)
    bots, total = await list_admin_bots(
        query=query, status=status, page=page, limit=limit
    )
    return {"bots": bots, "total": total, "page": page, "limit": limit}


@api_router.post("/api/admin/bots/{bot_id}/action")
async def admin_bot_action_endpoint(
    bot_id: int, request: Request, body: AdminBotActionRequest
):
    """Run a traced, entitlement-safe operational action on a customer bot."""
    admin = await get_current_admin(request)
    bot = await get_bot_by_id(bot_id)
    if not bot:
        raise HTTPException(status_code=404, detail="Бот не найден")

    if body.action == "reinstall_webhook":
        await _install_client_bot_webhook(bot, request)
        result = {
            "status": "ok",
            "message": "Webhook переустановлен",
            "botStatus": bot.status,
            "webhookUrl": f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot.id}",
        }
    else:
        # A platform operator cannot silently bypass a customer's purchased
        # license/PRO limits by starting their bot from the admin panel.
        result = await _toggle_client_bot(
            bot,
            request,
            action=body.action,
            allow_admin_entitlement_bypass=False,
        )

    await write_admin_audit_log(
        actor_telegram_id=admin.telegram_id,
        action=f"bot_{body.action}",
        target_type="bot",
        target_id=bot.id,
        details={"owner_id": bot.owner_id, "status": result["botStatus"]},
    )
    return result


@api_router.post("/api/admin/bots/{bot_id}/subscription")
async def grant_admin_bot_subscription_endpoint(
    bot_id: int, request: Request, body: AdminBotSubscriptionRequest
):
    """Grant or extend a bot's subscription (e.g. 3 months free) from the admin panel."""
    admin = await get_current_admin(request)
    try:
        return await grant_admin_bot_subscription(
            bot_id=bot_id,
            duration_days=body.days,
            is_lifetime=body.is_lifetime,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.delete("/api/admin/bots/{bot_id}/subscription")
async def revoke_admin_bot_subscription_endpoint(bot_id: int, request: Request):
    """Revoke a bot's subscription or lifetime license from the admin panel."""
    admin = await get_current_admin(request)
    try:
        return await revoke_admin_bot_subscription(
            bot_id=bot_id,
            actor_telegram_id=admin.telegram_id,
        )
    except AdminMutationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@api_router.get("/api/admin/bots/{bot_id}/readiness")
async def admin_bot_readiness_endpoint(bot_id: int, request: Request):
    """Expose the exact launch decision to an administrator without mutating a bot."""
    await get_current_admin(request)
    bot = await get_bot_by_id(bot_id)
    if not bot:
        raise HTTPException(status_code=404, detail="Бот не найден")
    is_ready, reasons = await _readiness_for_bot(bot)
    return {
        "isReady": is_ready,
        "reasons": reasons,
        "summary": (
            format_readiness_errors(reasons)
            if not is_ready
            else "Воронка готова к запуску."
        ),
    }


@api_router.post("/api/admin/bots/{bot_id}/archive-leads")
async def archive_admin_bot_leads_endpoint(bot_id: int, request: Request):
    """Reset CRM for a bot from administration."""
    admin = await get_current_admin(request)
    bot = await get_bot_by_id(bot_id)
    if not bot:
        raise HTTPException(status_code=404, detail="Бот не найден")
    archived_count, archived_broadcasts = await reset_bot_crm(bot.id)
    await write_admin_audit_log(
        actor_telegram_id=admin.telegram_id,
        action="bot_leads_archived",
        target_type="bot",
        target_id=bot.id,
        details={"owner_id": bot.owner_id, "archived_count": archived_count, "archived_broadcasts": archived_broadcasts},
    )
    return {"status": "ok", "archivedCount": archived_count, "archivedBroadcasts": archived_broadcasts}


@api_router.get("/api/admin/payments")
async def get_admin_saas_payments_endpoint(
    request: Request,
    status: str | None = Query(default=None, pattern="^(pending|succeeded|failed)$"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
):
    """List BotFlow's own payment history. Provider truth is read-only here."""
    await get_current_admin(request)
    payments, total = await list_admin_saas_payments(
        status=status, page=page, limit=limit
    )
    return {"payments": payments, "total": total, "page": page, "limit": limit}


@api_router.get("/api/admin/operations")
async def get_admin_operations_endpoint(
    request: Request,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
):
    """List paid client orders that still need fulfilment or owner notification."""
    await get_current_admin(request)
    operations, total = await list_admin_operations(page=page, limit=limit)
    return {"operations": operations, "total": total, "page": page, "limit": limit}


@api_router.post("/api/admin/operations/{payment_id}/retry")
async def retry_admin_operation_endpoint(payment_id: UUID, request: Request):
    """Retry only unfinished outbox work for an already verified client payment."""
    admin = await get_current_admin(request)
    try:
        requeued = await requeue_client_payment_delivery(payment_id)
    except ClientPaymentDeliveryRetryError as exc:
        event_bus.publish_user(
            admin.telegram_id,
            "operation_failed",
            {
                "operation": "payment_delivery_retry",
                "targetId": str(payment_id),
                "error": str(exc),
            },
        )
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        result = await process_client_payment_fulfillment(
            payment_id, request.app.state.session
        )
        await write_admin_audit_log(
            actor_telegram_id=admin.telegram_id,
            action="payment_delivery_retry",
            target_type="client_payment",
            target_id=str(payment_id),
            details={**requeued, **result},
        )
        event_bus.publish_user(
            admin.telegram_id,
            "operation_completed",
            {
                "operation": "payment_delivery_retry",
                "targetId": str(payment_id),
                "details": {**requeued, **result},
            },
        )
        return {"status": "ok", **requeued, **result}
    except Exception as exc:
        event_bus.publish_user(
            admin.telegram_id,
            "operation_failed",
            {
                "operation": "payment_delivery_retry",
                "targetId": str(payment_id),
                "error": str(exc),
            },
        )
        raise


@api_router.get("/api/admin/subscriptions")
async def get_admin_subscriptions_endpoint(
    request: Request,
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
):
    """List client recurring subscriptions for admin monitoring."""
    await get_current_admin(request)
    from database.requests.subscription_rq import list_subscriptions_for_admin
    subscriptions, total = await list_subscriptions_for_admin(status=status, page=page, limit=limit)
    return {"subscriptions": subscriptions, "total": total, "page": page, "limit": limit}


@api_router.post("/api/admin/subscriptions/{subscription_id}/cancel")
async def cancel_admin_subscription_endpoint(subscription_id: str, request: Request):
    """Cancel a recurring subscription by administrator."""
    admin = await get_current_admin(request)
    from database.requests.subscription_rq import cancel_subscription
    sub = await cancel_subscription(subscription_id, reason="Отменено администратором")
    if not sub:
        raise HTTPException(status_code=404, detail="Подписка не найдена.")

    await write_admin_audit_log(
        actor_telegram_id=admin.telegram_id,
        action="subscription_cancel",
        target_type="subscription",
        target_id=str(subscription_id),
        details={"bot_id": sub.bot_id, "lead_id": sub.lead_id},
    )
    return {"status": "ok", "message": "Подписка успешно отменена."}


@api_router.post("/api/admin/subscriptions/{subscription_id}/retry")
async def retry_admin_subscription_charge_endpoint(subscription_id: str, request: Request):
    """Manually trigger a recurring charge attempt for administrator."""
    admin = await get_current_admin(request)
    from services.recurring_charge import execute_recurring_charge
    success, msg = await execute_recurring_charge(subscription_id, manual=True)

    await write_admin_audit_log(
        actor_telegram_id=admin.telegram_id,
        action="subscription_manual_charge",
        target_type="subscription",
        target_id=str(subscription_id),
        details={"success": success, "message": msg},
    )
    if not success:
        raise HTTPException(status_code=422, detail=msg)
    return {"status": "ok", "message": msg}


@api_router.get("/api/bots/{bot_id}/subscriptions")
async def get_bot_subscriptions_endpoint(
    bot_id: int,
    request: Request,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
):
    """List recurring subscriptions belonging to a specific client bot."""
    await get_owned_bot(bot_id, request)
    from database.requests.subscription_rq import list_subscriptions_by_bot
    subscriptions, total = await list_subscriptions_by_bot(bot_id, page=page, limit=limit)
    return {"subscriptions": subscriptions, "total": total, "page": page, "limit": limit}


@api_router.post("/api/bots/{bot_id}/subscriptions/{subscription_id}/cancel")
async def cancel_bot_subscription_endpoint(
    bot_id: int,
    subscription_id: str,
    request: Request,
):
    """Cancel a recurring subscription by bot owner."""
    await get_owned_bot(bot_id, request)
    from database.requests.subscription_rq import cancel_subscription, get_subscription_by_id
    sub = await get_subscription_by_id(subscription_id)
    if not sub or sub.bot_id != bot_id:
        raise HTTPException(status_code=404, detail="Подписка не найдена.")
    await cancel_subscription(subscription_id, reason="Отменено владельцем бота")
    return {"status": "ok", "message": "Подписка отменена."}


@api_router.get("/api/admin/audit-log")
async def get_admin_audit_log_endpoint(
    request: Request,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
):
    """Read append-only administrative history."""
    await get_current_admin(request)
    entries, total = await list_admin_audit_log(page=page, limit=limit)
    return {"entries": entries, "total": total, "page": page, "limit": limit}


@api_router.get("/api/admin/system")
async def get_admin_system_endpoint(request: Request):
    """Expose only the current process' verifiable scheduler state to admins."""
    await get_current_admin(request)
    # Import lazily: the scheduler owns an HTTP session and must not be
    # initialised merely because a regular API route is imported or tested.
    from services.scheduler import get_scheduler_health

    return get_scheduler_health()


@api_router.api_route("/api/admin/logs/stream", methods=["GET", "POST"])
async def admin_logs_stream_endpoint(request: Request):
    """Server-Sent Events stream for live server logs with initial 100-log history."""
    await get_current_admin(request)
    from services.log_stream import log_buffer

    async def log_generator():
        queue = log_buffer.subscribe()
        try:
            # Yield initial batch of recent logs
            recent_logs = log_buffer.get_recent()
            yield f"event: initial\ndata: {json.dumps(recent_logs, ensure_ascii=False)}\n\n"

            while True:
                try:
                    if await request.is_disconnected():
                        break
                except Exception:
                    pass
                try:
                    log_item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    payload = json.dumps(log_item, ensure_ascii=False)
                    yield f"event: log\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            pass
        finally:
            log_buffer.unsubscribe(queue)

    return StreamingResponse(
        log_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@api_router.delete("/api/admin/logs")
async def admin_clear_logs_endpoint(request: Request):
    """Clear in-memory server log ring buffer."""
    await get_current_admin(request)
    from services.log_stream import log_buffer

    log_buffer.clear()
    return {"status": "ok", "message": "Логи очищены"}



# ── Спец-ссылки доступа (период / бессрочно / один бот бесплатно) ──


def _access_link_payload(link) -> dict:
    return {
        "id": str(link.id),
        "token": link.token,
        "note": link.note,
        "kind": link.kind,
        "days": link.days,
        "expiresAt": link.expires_at.isoformat() if link.expires_at else None,
        "maxActivations": link.max_activations,
        "activationsCount": link.activations_count,
        "validUntil": link.valid_until.isoformat() if link.valid_until else None,
        "freeBotsCount": getattr(link, "free_bots_count", 1),
        "isPermanent": getattr(link, "is_permanent", False),
        "isActive": link.is_active,
        "activatedBy": link.activated_by,
        "activatedAt": link.activated_at.isoformat() if link.activated_at else None,
        "createdAt": link.created_at.isoformat(),
    }


def _parse_iso_datetime(raw, field: str):
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"Некорректная дата: {field}"
        ) from exc


@api_router.get("/api/admin/access-links")
async def list_access_links_endpoint(request: Request):
    await get_current_admin(request)
    from database.requests.access_link_rq import list_access_links

    links = await list_access_links()
    return {"links": [_access_link_payload(link) for link in links]}


@api_router.post("/api/admin/access-links")
async def create_access_link_endpoint(request: Request, body: dict):
    await get_current_admin(request)
    from database.requests.access_link_rq import create_access_link

    kind = str(body.get("kind") or "period")
    days = body.get("days")
    max_activations = body.get("maxActivations") or 1
    free_bots_count = body.get("freeBotsCount") or 1
    is_permanent = bool(body.get("isPermanent", False))
    try:
        link = await create_access_link(
            kind=kind,
            days=int(days) if days else None,
            expires_at=_parse_iso_datetime(body.get("expiresAt"), "окончание доступа"),
            note=str(body.get("note") or "") or None,
            max_activations=int(max_activations),
            valid_until=_parse_iso_datetime(
                body.get("validUntil"), "срок жизни ссылки"
            ),
            free_bots_count=int(free_bots_count),
            is_permanent=is_permanent,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _access_link_payload(link)


@api_router.post("/api/admin/access-links/{link_id}/deactivate")
async def deactivate_access_link_endpoint(link_id: UUID, request: Request):
    await get_current_admin(request)
    from database.requests.access_link_rq import deactivate_access_link

    ok = await deactivate_access_link(link_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Ссылка не найдена")
    return {"status": "ok"}


async def _receipt_owner(user, email):
    email = (email or "").strip().lower()
    if not valid_email(email):
        raise HTTPException(422, "Укажите корректный email для чеков.")
    if email != user.email or not user.email_receipts_enabled:
        user = await update_user_notification_settings(
            user.id, email=email, email_receipts_enabled=True,
            email_billing_notifications_enabled=user.email_billing_notifications_enabled,
        )
    return user


async def _check_purchase(bot, user):
    if bot.owner_id != user.id or bot.has_lifetime_license or is_pro_active(user):
        raise HTTPException(409, "Проверьте владельца и действующий доступ бота.")
    ready, reasons = await _readiness_for_bot(bot)
    if not ready or (not bot.bot_token_enc and getattr(bot, "platform", None) != "max"):
        raise HTTPException(409, format_readiness_errors(reasons) or "Подключите Telegram перед оплатой.")


@api_router.post("/api/billing/checkout", response_model=BillingCheckoutResponse)
async def create_billing_checkout(request: Request, body: BillingCheckoutRequest):
    if not body.offer_accepted:
        raise HTTPException(status_code=422, detail="Подтвердите согласие с публичной офертой перед оплатой.")
    if not BILLING_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Оплата временно недоступна — приложение на тесте. Доступ выдаёт поддержка.",
        )
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    if not body.bot_id:
        raise HTTPException(422, "Выберите бота для оплаты.")
    bot = await get_owned_bot(int(body.bot_id), request)
    _check_platform(bot, body)
    await _check_purchase(bot, user)
    user = await _receipt_owner(user, body.email)
    try:
        # Итог берём из серверного квоута бота: база 990 ₽ + доплаты за функционал.
        quote_total_rub = _quote_for_bot(bot).total_minor // 100
        if body.confirmed_amount_rub != quote_total_rub:
            raise HTTPException(409, "Стоимость изменилась. Обновите страницу.")
        checkout = await create_checkout(
            user.id,
            body.product,
            receipt_email=user.email, auto_renew=body.auto_renew,
            amount_rub=quote_total_rub,
            bot_id=bot.id,
            offer_accepted=body.offer_accepted,
        )
    except BillingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return checkout


@api_router.put("/api/profile/notification-settings")
async def update_notification_settings(
    request: Request, body: NotificationSettingsRequest
):
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    email = body.email.strip().lower() if body.email else None
    if not valid_email(email):
        raise HTTPException(status_code=422, detail="Введите корректный email.")
    updated = await update_user_notification_settings(
        user.id,
        email=email,
        email_receipts_enabled=True,
        email_billing_notifications_enabled=body.email_billing_notifications_enabled,
    )
    return _user_payload(updated or user, current_user.telegram_id)


@api_router.get("/api/billing/catalog")
async def billing_catalog(request: Request):
    await get_current_user(request)
    return {
        "products": [
            {
                "id": "pro",
                "name": "Подписка бота",
                "price": PRODUCTS["pro"][1],
                "period": "month",
            },
        ]
    }


@api_router.get("/api/billing/status")
async def billing_status(request: Request):
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    from database.models import SaasPayment, BotConfig, async_session
    from sqlalchemy import select, or_
    async with async_session() as session:
        orders = (await session.execute(select(SaasPayment, BotConfig.display_name)
            .outerjoin(BotConfig, BotConfig.id == SaasPayment.bot_id)
            .where(SaasPayment.user_id == user.id, or_(
                SaasPayment.status != "pending", SaasPayment.yookassa_payment_id.is_not(None),
                SaasPayment.request_enc.is_not(None),
                SaasPayment.created_at > datetime.now(timezone.utc) - timedelta(minutes=5)))
            .order_by(SaasPayment.created_at.desc()).limit(50))).all()
    return {**_user_payload(user, current_user.telegram_id), "cards": card_list(user),
            "payments": [{"id": str(p.id), "name": name or "BotFlow", "amount": int(p.amount),
                          "date": (p.paid_at or p.created_at).isoformat(), "status": p.status,
                          "renewal": bool(p.attempt), "botId": p.bot_id, "url": p.confirmation_url} for p, name in orders]}


@api_router.post("/api/billing/payment-method/setup")
async def start_payment_method_setup(request: Request, body: dict):
    if not BILLING_ENABLED:
        raise HTTPException(status_code=403, detail="Оплата пока выключена для этого приложения.")
    if body.get("recurringAccepted") is not True:
        raise HTTPException(status_code=422, detail="Подтвердите условия регулярных списаний.")
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    try:
        return await create_card_binding(user.id)
    except BillingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.post("/api/billing/payment-method/confirm")
async def confirm_payment_method_setup(request: Request, body: dict):
    from database.models import PaymentMethodSetup, User, async_session
    from sqlalchemy import select, update

    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    try:
        setup_id = UUID(str(body.get("setupId")))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="Не удалось определить привязку карты.") from exc
    async with async_session() as session:
        setup = await session.scalar(select(PaymentMethodSetup).where(
            PaymentMethodSetup.id == setup_id,
            PaymentMethodSetup.user_id == user.id,
        ).with_for_update())
        if not setup:
            raise HTTPException(status_code=404, detail="Привязка карты не найдена.")
        if setup.status == "active":
            db_user = await session.get(User, user.id)
            return _user_payload(db_user or user, current_user.telegram_id)
        if setup.status != "pending":
            raise HTTPException(status_code=409, detail="Эта привязка карты уже отменена. Начните привязку заново.")
        if setup.created_at < datetime.now(timezone.utc) - timedelta(days=1):
            setup.status = "failed"
            await session.commit()
            raise HTTPException(status_code=410, detail="Срок этой ссылки истёк. Начните привязку карты заново.")
        if not setup.yookassa_payment_id:
            raise HTTPException(status_code=409, detail="YooKassa ещё не создала запрос привязки.")
        try:
            from services.saas_billing import _credentials
            shop_id, secret_key = _credentials()
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"https://api.yookassa.ru/v3/payment_methods/{setup.yookassa_payment_id}",
                    auth=(shop_id, secret_key),
                )
        except (httpx.HTTPError, BillingError) as exc:
            raise HTTPException(status_code=503, detail="Не удалось проверить привязку в YooKassa.") from exc
        if response.status_code != 200:
            raise HTTPException(status_code=503, detail="YooKassa пока не подтвердила привязку.")
        method = response.json()
        if (method.get("status") != "active" or method.get("saved") is not True
                or method.get("id") != setup.yookassa_payment_id or method.get("type") != "bank_card"):
            if method.get("status") == "inactive":
                setup.status = "failed"
                await session.commit()
                raise HTTPException(status_code=400, detail="Привязка карты отменена в YooKassa.")
            raise HTTPException(status_code=409, detail="Привязка ещё не завершена. Вернитесь после подтверждения YooKassa.")
        db_user = await session.get(User, user.id, with_for_update=True)
        add_primary(db_user, crypto.encrypt(method["id"]), method.get("title"))
        setup.yookassa_payment_id = None
        setup.provider_payment_method_id = None
        setup.status = "active"
        await session.execute(update(PaymentMethodSetup).where(
            PaymentMethodSetup.user_id == user.id,
            PaymentMethodSetup.id != setup.id,
            PaymentMethodSetup.status == "pending",
        ).values(status="failed"))
        await session.commit()
        await session.refresh(db_user)
        return _user_payload(db_user, current_user.telegram_id)


@api_router.post("/api/billing/payment-method/remove")
async def remove_payment_method(request: Request, body: dict):
    from database.models import BotSubscription, BotConfig, PaymentMethodSetup, User, async_session
    from sqlalchemy import select, update

    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    async with async_session() as session:
        db_user = await session.get(User, user.id, with_for_update=True)
        items = cards(db_user)
        selected = next((c for c in items if card_id(c) == body.get("cardId")), None)
        if selected is None:
            raise HTTPException(409, "Обновите список карт.")
        if selected == items[0] and len(items) > 1 and body.get("primary") is not True:
            raise HTTPException(409, "Сначала выберите другую основную карту.")
        items.remove(selected)
        if body.get("primary") is True:
            items.insert(0, selected)
        save_cards(db_user, items)
        if items:
            await session.commit()
            return _user_payload(db_user, current_user.telegram_id)
        from database.models import SaasPayment
        await session.execute(update(SaasPayment).where(
            SaasPayment.user_id == user.id, SaasPayment.status == "pending"
        ).values(renewal_disabled_at=datetime.now(timezone.utc)))
        db_user.subscription_recurring_consent_at = None
        db_user.subscription_auto_renew = False
        db_user.subscription_next_retry_at = None
        await session.execute(
            update(PaymentMethodSetup)
            .where(PaymentMethodSetup.user_id == user.id, PaymentMethodSetup.status == "pending")
            .values(status="failed")
        )
        await session.execute(
            update(BotSubscription)
            .where(BotSubscription.bot_id.in_(select(BotConfig.id).where(BotConfig.owner_id == user.id)))
            .values(auto_renew=False, next_retry_at=None, retry_count=0, grace_until=None)
        )
        await session.commit()
        await session.refresh(db_user)
        return _user_payload(db_user, current_user.telegram_id)


@api_router.post("/api/billing/activate-bot")
async def activate_bot_with_saved_card(request: Request, body: BillingActivateBotRequest):
    if not BILLING_ENABLED:
        raise HTTPException(status_code=403, detail="Оплата пока выключена для этого приложения.")
    if not body.offer_accepted:
        raise HTTPException(status_code=422, detail="Подтвердите оферту и сумму списания.")
    bot = await get_owned_bot(body.bot_id, request)
    _check_platform(bot, body)
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    if bot.has_lifetime_license or is_pro_active(user):
        return await _toggle_client_bot(bot, request, action="start", allow_admin_entitlement_bypass=False)
    subscription = await get_bot_subscription(bot.id)
    now = datetime.now(timezone.utc)
    if subscription and bot_entitlement_service.can_publish(subscription) and subscription.ends_at and subscription.ends_at > now:
        return await _toggle_client_bot(bot, request, action="start", allow_admin_entitlement_bypass=False)
    amount = _quote_for_bot(bot).total_minor // 100
    if amount != body.confirmed_amount_rub:
        raise HTTPException(status_code=409, detail={"message": "Цена изменилась. Проверьте сумму и подтвердите ещё раз.", "amountRub": amount})
    if not user.subscription_payment_method_enc:
        raise HTTPException(status_code=409, detail="Сначала оплатите первый период через YooKassa или привяжите карту.")
    await _check_purchase(bot, user)
    if body.card_id != card_id(cards(user)[0]):
        raise HTTPException(409, "Карта изменилась. Обновите страницу.")
    user = await _receipt_owner(user, body.email)
    if not cards(user) or body.card_id != card_id(cards(user)[0]):
        raise HTTPException(409, "Карта изменилась. Обновите страницу.")
    try:
        paid, _ = await create_recurring_payment(
            user, amount_rub=amount, bot_id=bot.id, attempt=0, offer_accepted=True, auto_renew=body.auto_renew
        )
    except BillingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not paid:
        return {"status": "payment_pending", "message": "После подтверждения оплаты бот запустится автоматически."}
    refreshed_bot = await get_owned_bot(bot.id, request)
    return await _toggle_client_bot(refreshed_bot, request, action="start", allow_admin_entitlement_bypass=False)


@api_router.post("/api/billing/cancel")
async def cancel_billing(request: Request, body: BillingCancelRequest | None = None):
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    if body and body.bot_id:
        await get_owned_bot(int(body.bot_id), request)
        await set_bot_subscription_auto_renew(int(body.bot_id), False)
    else:
        user = await cancel_subscription_auto_renew(user.id) or user
    return _user_payload(user, current_user.telegram_id)


@api_router.post("/api/billing/auto-renew")
async def toggle_billing_auto_renew(request: Request, body: BillingAutoRenewRequest):
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    if body and body.bot_id:
        bot = await get_owned_bot(int(body.bot_id), request)
        sub = await get_bot_subscription(bot.id)
        if bot.owner_id != user.id or not sub:
            raise HTTPException(403, "Подписка недоступна.")
        if body.enabled and (not valid_email(user.email) or sub.status != "active"
                             or not sub.ends_at or sub.ends_at <= datetime.now(timezone.utc)):
            raise HTTPException(409, "Сохраните email и оплатите действующий период.")
        if body.enabled and not user.subscription_payment_method_enc:
            raise HTTPException(status_code=409, detail="Сначала привяжите карту для автосписаний.")
        if not await set_bot_subscription_auto_renew(int(body.bot_id), body.enabled):
            raise HTTPException(409, "Не удалось изменить продление. Проверьте срок и стоимость подписки.")
    else:
        if not body.enabled:
            user = await cancel_subscription_auto_renew(user.id) or user
        elif not user.subscription_payment_method_enc:
            raise HTTPException(status_code=409, detail="Сначала привяжите карту для автосписаний.")
    return _user_payload(user, current_user.telegram_id)


@api_router.get("/api/gateway-connections")
async def list_gateway_connections_api(request: Request):
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    connections = await list_gateway_connections(user.id)
    return {
        "connections": [
            {
                "id": str(connection.id),
                "provider": connection.provider,
                "displayName": connection.display_name,
                "status": connection.status,
                "verifiedAt": (
                    connection.verified_at.isoformat()
                    if connection.verified_at
                    else None
                ),
                "createdAt": connection.created_at.isoformat(),
            }
            for connection in connections
        ]
    }


@api_router.post("/api/gateway-connections")
async def create_gateway_connection_api(
    request: Request, body: GatewayConnectionCreateRequest
):
    current_user = await get_current_user(request)
    user = await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    is_valid, message = await validate_payment_credentials(
        body.provider, body.credentials
    )
    if not is_valid:
        raise HTTPException(status_code=400, detail=message)
    connection = await create_gateway_connection(
        owner_id=user.id,
        provider=body.provider,
        display_name=body.display_name.strip(),
        credentials_enc=crypto.encrypt(json.dumps(body.credentials)),
    )
    return {
        "id": str(connection.id),
        "provider": connection.provider,
        "displayName": connection.display_name,
        "status": connection.status,
        "verifiedAt": None,
        "createdAt": connection.created_at.isoformat(),
    }


@api_router.get("/api/bots")
async def list_bots(request: Request):
    current_user = await get_current_user(request)
    state = getattr(request, "state", None)
    user = (
        getattr(state, "db_user", None) if state is not None else None
    ) or await create_user_if_not_exists(telegram_id=current_user.telegram_id)
    bots = await get_user_bots(owner_id=user.id)
    subscriptions = await get_user_bot_subscriptions(owner_id=user.id)
    bot_ids = [b.id for b in bots]
    payment_stats = await get_bulk_client_payment_stats(bot_ids)

    bots_resp = []
    for b in bots:
        resp = BotApiResponse.from_orm_bot(b, TG_WEBHOOK_URL, WEBHOOK_URL)
        _fill_bot_card_stats(resp, payment_stats[b.id])
        subscription = subscriptions.get(b.id)
        if subscription is not None:
            resp.subscription_status = subscription.status
            resp.subscription_ends_at = (
                subscription.ends_at.isoformat() if subscription.ends_at else None
            )
            resp.subscription_amount_rub = subscription.amount_rub
            resp.subscription_auto_renew = subscription.auto_renew
            resp.subscription_retry_at = (subscription.next_retry_at.isoformat()
                                          if subscription.retry_count and subscription.next_retry_at else None)
        bots_resp.append(resp)

    return {"bots": [b.model_dump(by_alias=True) for b in bots_resp]}


@api_router.post("/api/bots")
async def create_bot(request: Request, body: BotCreateApiRequest):
    current_user = await get_current_user(request)
    if body.owner_user_id is not None:
        # Legacy admin clients keep working, without silently creating for the caller.
        admin = await get_current_admin(request)
        # Cached Telegram-only Mini Apps omit platform and send paymentCreds={}.
        # Only the legacy route accepts these defaults; never accept credentials.
        if body.token or body.payment_provider or body.payment_creds or body.offer_url or body.offer_installments:
            raise HTTPException(422, "Сначала создайте черновик. Затем настройте интеграции в карточке бота.")
        try:
            bot, _ = await create_admin_owner_bot(
                owner_id=body.owner_user_id, display_name=body.display_name, platform=body.platform,
                actor_telegram_id=admin.telegram_id,
            )
        except AdminBotLifecycleError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        return BotApiResponse.from_orm_bot(bot, TG_WEBHOOK_URL, WEBHOOK_URL).model_dump(by_alias=True)
    if body.platform != "telegram" and body.token:
        raise HTTPException(409, "Токен MAX подключается в разделе «Интеграции» после создания бота.")
    target_owner = await create_user_if_not_exists(telegram_id=current_user.telegram_id)

    user_bots = await get_user_bots(owner_id=target_owner.id)
    if not body.display_name or not body.display_name.strip():
        bot_count = len(user_bots)
        body.display_name = "Мой бот" if bot_count == 0 else f"Мой бот {bot_count + 1}"

    _validate_installments(body.payment_provider, body.offer_installments)

    if body.payment_provider and body.payment_creds is not None:
        is_valid, validation_message = await validate_payment_credentials(
            body.payment_provider,
            body.payment_creds,
        )
        if not is_valid:
            raise HTTPException(status_code=400, detail=validation_message)

    tg_bot_id = None
    username = None
    token_enc = None
    if body.token:
        from aiogram import Bot
        from aiogram.client.default import DefaultBotProperties

        try:
            temp_bot = Bot(
                token=body.token,
                session=request.app.state.session,
                default=DefaultBotProperties(parse_mode="HTML"),
            )
            me = await temp_bot.get_me()
            tg_bot_id = me.id
            username = me.username
        except Exception:
            logger.warning("Не удалось проверить токен бота Telegram.")
            raise HTTPException(
                status_code=400,
                detail="Неверный токен Telegram бота. Проверьте токен от @BotFather.",
            )

        existing = await get_bot_by_tg_id(tg_bot_id)
        if existing:
            raise HTTPException(
                status_code=409, detail="Этот бот уже добавлен в систему."
            )
        token_enc = crypto.encrypt(body.token)
    creds_enc = None
    if body.payment_creds:
        normalized_creds = normalize_payment_credentials(
            body.payment_provider, body.payment_creds
        )
        creds_enc = crypto.encrypt(json.dumps(normalized_creds)) if normalized_creds else None

    bot = await create_bot_config(
        owner_id=target_owner.id,
        platform=body.platform,
        display_name=body.display_name,
        tg_bot_id=tg_bot_id,
        username=username,
        bot_token_enc=token_enc,
        payment_provider=body.payment_provider,
        payment_creds_enc=creds_enc,
        offer_url=body.offer_url,
        offer_installments=body.offer_installments,
    )

    available_slots = (getattr(target_owner, "lifetime_slots", 0) or 0) - sum(
        1 for b in user_bots if getattr(b, "has_lifetime_license", False)
    )
    if available_slots > 0 and not is_pro_active(target_owner) and getattr(bot, "id", None):
        await apply_available_free_slot_to_bot(target_owner.telegram_id, bot.id)
    if not body.token:
        resp = BotApiResponse.from_orm_bot(bot, TG_WEBHOOK_URL, WEBHOOK_URL)
        return resp.model_dump(by_alias=True)

    try:
        temp_bot = Bot(token=body.token, session=request.app.state.session)
        await temp_bot.set_webhook(
            url=f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot.id}",
            secret_token=SECRET_KEY,
            drop_pending_updates=True,
            allowed_updates=CLIENT_BOT_ALLOWED_UPDATES,
        )
    except Exception as exc:
        logger.warning(
            "Не удалось установить webhook для нового бота %s: %s", bot.id, exc
        )
        try:
            await delete_bot_config(bot.id)
        except Exception as cleanup_exc:
            logger.exception(
                "Не удалось удалить черновик бота %s после сбоя webhook: %s",
                bot.id,
                cleanup_exc,
            )
        raise HTTPException(
            status_code=502,
            detail="Telegram не подтвердил подключение бота. Повторите попытку.",
        ) from exc

    resp = BotApiResponse.from_orm_bot(bot, TG_WEBHOOK_URL, WEBHOOK_URL)
    return resp.model_dump(by_alias=True)


@api_router.get("/api/bots/{bot_id}")
async def get_bot(bot_id: int, request: Request):
    bot = await get_owned_bot(bot_id, request)
    resp = BotApiResponse.from_orm_bot(bot, TG_WEBHOOK_URL, WEBHOOK_URL)
    if bot.owner_id == request.state.db_user.id:
        return resp.model_dump(by_alias=True)
    # get_owned_bot only allows a non-owner through for an authenticated admin.
    data = resp.model_dump(by_alias=True, exclude={"token_preview", "payment_credentials_preview"})
    if bot.status != "archived":
        data["adminIntegrationOwner"] = {
            "id": bot.owner_id, "username": getattr(bot.owner, "username", None),
        }
    return data


@api_router.patch("/api/bots/{bot_id}")
@api_router.put("/api/bots/{bot_id}")
async def update_bot(bot_id: int, request: Request, body: BotUpdateApiRequest):
    bot = await get_owned_bot(bot_id, request)
    current_user = await get_current_user(request)
    managing_client = bot.owner_id != request.state.db_user.id
    if managing_client and (
        body.token is not None or body.payment_provider is not None or body.payment_creds is not None
    ):
        if body.token is not None:
            raise HTTPException(403, "Меняйте токен в разделе «Интеграции» выбранного бота.")
        raise HTTPException(403, "Откройте «Платёжка и токен» в карточке владельца в админке.")
    if body.token is not None and bot.status == "archived":
        raise HTTPException(409, "Бот находится в архиве. Его токен не меняется.")
    data = await _apply_bot_update(bot, current_user, request, body)
    if managing_client:
        data.pop("tokenPreview", None)
        data.pop("paymentCredentialsPreview", None)
    return data


ADMIN_CASHIER_HISTORY_MESSAGE = (
    "У бота есть счета, оплаты или подписки. Реквизиты не изменены: сначала согласуйте перенос кассы."
)


class AdminBotIntegrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr | None = None
    paymentProvider: Literal["yookassa", "robokassa", "prodamus"] | None = None
    paymentCreds: dict[str, SecretStr] | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_credential_input(cls, data):
        # The global validation handler formats field paths. Never put untrusted
        # credential dictionary keys (which might be pasted secrets) in those paths.
        if isinstance(data, dict):
            if data.keys() - {"token", "paymentProvider", "paymentCreds"}:
                raise ValueError("Недопустимые поля интеграции.")
            credentials = data.get("paymentCreds")
            if isinstance(credentials, dict) and any(not isinstance(value, str) for value in credentials.values()):
                raise ValueError("Реквизиты кассы должны быть строками.")
        return data


@api_router.patch("/api/admin/users/{user_id}/bots/{bot_id}/integrations")
async def update_admin_bot_integrations(
    user_id: int, bot_id: int, request: Request, body: AdminBotIntegrationRequest,
):
    admin, bot = await get_scoped_admin_bot(user_id, bot_id, request)
    if body.token is not None and body.paymentProvider is None and body.paymentCreds is None:
        return await _connect_admin_telegram(bot, admin, request, body.token)
    if body.token is not None or not body.paymentProvider or not body.paymentCreds:
        raise HTTPException(422, "Сохраняйте отдельно: токен Telegram или реквизиты кассы.")
    if await bot_has_cashier_history(bot_id):
        raise HTTPException(409, ADMIN_CASHIER_HISTORY_MESSAGE)
    update = BotUpdateApiRequest(
        paymentProvider=body.paymentProvider,
        paymentCreds={key: secret.get_secret_value() for key, secret in body.paymentCreds.items()},
    )
    audit = AdminAuditLog(
        actor_telegram_id=admin.telegram_id, action="bot_cashier_connection_changed", target_type="bot",
        target_id=str(bot_id), details={"owner_id": user_id, "provider": body.paymentProvider},
    )
    return await _apply_bot_update(bot, admin, request, update, admin_audit=audit)


async def _connect_admin_telegram(
    bot: BotConfig, admin: TelegramUser, request: Request, secret: SecretStr,
):
    if bot.platform != "telegram":
        raise HTTPException(409, "В этом боте выбран MAX. Введите токен MAX в разделе «Интеграции».")
    token = secret.get_secret_value().strip()
    if not token:
        raise HTTPException(422, "Вставьте токен Telegram от @BotFather.")
    from aiogram import Bot
    from aiogram.exceptions import TelegramNetworkError

    shared_session = getattr(request.app.state, "session", None)
    temp_bot = None
    try:
        try:
            temp_bot = Bot(token=token, session=shared_session)
            me = await temp_bot.get_me(request_timeout=8)
        except (TelegramNetworkError, TimeoutError):
            raise HTTPException(502, "Не удалось связаться с Telegram. Токен не сохранён.") from None
        except Exception:
            raise HTTPException(400, "Проверьте токен Telegram от @BotFather.") from None

        async def set_webhook() -> None:
            try:
                accepted = await temp_bot.set_webhook(
                    url=f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot.id}",
                    secret_token=SECRET_KEY,
                    drop_pending_updates=False,
                    allowed_updates=CLIENT_BOT_ALLOWED_UPDATES,
                    request_timeout=8,
                )
            except Exception:
                raise HTTPException(502, "Не удалось подключить вебхук Telegram. Токен не сохранён.") from None
            if not accepted:
                raise HTTPException(502, "Telegram не принял вебхук. Токен не сохранён.")

        audit = AdminAuditLog(
            actor_telegram_id=admin.telegram_id, action="bot_telegram_connection_changed", target_type="bot",
            target_id=str(bot.id), details={"owner_id": bot.owner_id, "platform": "telegram"},
        )
        try:
            updated = await save_admin_telegram_connection(
                bot_id=bot.id, owner_id=bot.owner_id, tg_bot_id=me.id, username=me.username,
                token_enc=crypto.encrypt(token), admin_audit=audit, set_webhook=set_webhook,
            )
        except AdminTelegramConnectionConflict as exc:
            raise HTTPException(409, str(exc)) from None
        if updated is None:
            raise HTTPException(404, "Бот больше недоступен у этого владельца.")
        response = BotApiResponse.from_orm_bot(updated, TG_WEBHOOK_URL, WEBHOOK_URL)
        return response.model_dump(
            by_alias=True, exclude={"token_preview", "payment_credentials_preview"},
        )
    finally:
        if temp_bot is not None and shared_session is None:
            await temp_bot.session.close()


async def _apply_bot_update(
    bot: BotConfig, current_user: TelegramUser, request: Request, body: BotUpdateApiRequest,
    *, admin_audit: AdminAuditLog | None = None,
):
    bot_id = bot.id
    _check_platform(bot, body)
    if body.token and getattr(bot, "platform", "telegram") != "telegram":
        raise HTTPException(409, "Для Telegram создайте отдельного бота. Мессенджер изменить нельзя.")

    update_data = {}
    token_changed = False
    effective_provider = body.payment_provider or bot.payment_provider
    _validate_installments(
        effective_provider,
        (
            body.offer_installments
            if body.offer_installments is not None
            else bot.offer_installments
        ),
    )

    if body.display_name is not None:
        update_data["display_name"] = body.display_name
    if body.offer_url is not None:
        update_data["offer_url"] = body.offer_url
        if body.offer_url:
            if bot.offer_slug:
                from services import offer_document as offer_doc
                offer_doc.cache_drop(bot.offer_slug)
            update_data["offer_file_id"] = None
            update_data["offer_file_name"] = None
            update_data["offer_file_mime"] = None
            update_data["offer_slug"] = None
    if body.offer_installments is not None:
        update_data["offer_installments"] = body.offer_installments
    if body.payment_provider is not None:
        update_data["payment_provider"] = body.payment_provider
        if body.payment_provider != bot.payment_provider and body.payment_creds is None:
            update_data["payment_creds_enc"] = None
    if body.payment_creds is not None:
        provider_changed = bool(
            body.payment_provider and body.payment_provider != bot.payment_provider
        )
        merged_credentials = _merged_payment_credentials(
            bot, body.payment_creds, provider_changed, effective_provider
        )
        is_valid, validation_message = await validate_payment_credentials(
            effective_provider,
            merged_credentials,
        )
        if not is_valid:
            raise HTTPException(status_code=400, detail=validation_message)
        update_data["payment_creds_enc"] = crypto.encrypt(
            json.dumps(merged_credentials)
        )

    if body.token:
        if bot.is_token_locked and not (
            is_pro_active(bot.owner) or current_user.telegram_id in ADMIN_TELEGRAM_IDS
        ):
            raise HTTPException(
                status_code=403,
                detail="Изменение токена заблокировано для активного бота с пользователями.",
            )
        from aiogram import Bot

        try:
            temp_bot = Bot(token=body.token, session=request.app.state.session)
            me = await temp_bot.get_me()
        except Exception as exc:
            raise HTTPException(400, "Проверьте токен Telegram от @BotFather.") from exc
        existing = await get_bot_by_tg_id(me.id)
        if existing and existing.id != bot.id:
            raise HTTPException(409, "Этот бот уже добавлен в систему.")
        try:
            update_data["tg_bot_id"] = me.id
            update_data["username"] = me.username
            await temp_bot.set_webhook(
                url=f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot.id}",
                secret_token=SECRET_KEY,
                drop_pending_updates=True,
                allowed_updates=CLIENT_BOT_ALLOWED_UPDATES,
            )
        except Exception as exc:
            raise HTTPException(502, "Не удалось подключить вебхук Telegram.") from exc
        update_data["bot_token_enc"] = crypto.encrypt(body.token)
        update_data["media_sync_done"] = False
        # Keep the webhook only for the owner's /start synchronization, but do
        # not leave the replacement bot publicly serving an incomplete funnel.
        if (
            getattr(bot, "lifecycle_status", None) != "archived"
            and bot.status != "archived"
        ):
            await bot_lifecycle_service.transition(bot, "paused", reason="integration")
            update_data["status"] = bot.status
            update_data["lifecycle_status"] = bot.lifecycle_status
            update_data["pause_reason"] = bot.pause_reason
        # Telegram file_id values belong to a particular bot token.  Never let
        # a new token reuse files uploaded through the previous bot.
        update_data["offer_file_id"] = None
        update_data["offer_file_name"] = None
        update_data["offer_file_mime"] = None
        update_data["offer_slug"] = None
        schema = dict(bot.funnel_schema or {})
        for node in schema.get("nodes") or []:
            if node.get("mediaFileId") or node.get("mediaAssets"):
                node["mediaFileId"] = None
                node["mediaAssetId"] = None
                node["mediaType"] = None
                node["media"] = False
                node["mediaAssets"] = []
            for tariff in node.get("tariffs") or []:
                if isinstance(tariff, dict) and tariff.get("mediaFileId"):
                    tariff["mediaFileId"] = None
                    tariff["mediaAssetId"] = None
                    tariff["mediaType"] = None
                    tariff["media"] = False
        update_data["funnel_schema"] = schema
        token_changed = True

    from database.requests.bot_rq import BotPlatformConflict
    try:
        if admin_audit is None:
            updated_bot = await update_bot_config(bot_id, **update_data)
        else:
            updated_bot = await update_bot_config(
                bot_id, expected_owner_id=bot.owner_id, admin_audit=admin_audit, **update_data,
            )
    except BotCashierHistoryConflict:
        raise HTTPException(409, ADMIN_CASHIER_HISTORY_MESSAGE) from None
    except BotPlatformConflict as exc:
        raise HTTPException(409, "Бот уже подключён к другой платформе.") from exc
    if admin_audit is not None and updated_bot is None:
        raise HTTPException(404, "Бот больше недоступен у этого владельца.")
    resp = BotApiResponse.from_orm_bot(updated_bot or bot, TG_WEBHOOK_URL, WEBHOOK_URL)
    excluded = {"token_preview", "payment_credentials_preview"} if admin_audit is not None else set()
    res_dict = resp.model_dump(by_alias=True, exclude=excluded)
    res_dict["token_changed"] = token_changed
    return res_dict


@api_router.delete("/api/bots/{bot_id}")
async def delete_bot(bot_id: int, request: Request):
    bot = await get_owned_bot(bot_id, request)
    account = getattr(request.state, "db_user", None)
    if account is None or account.id != bot.owner_id:
        raise HTTPException(403, "Для удаления бота другого владельца откройте его профиль в админке.")
    return await _delete_scoped_bot(bot_id, account.id, request, actor_telegram_id=None)


@api_router.post("/api/bots/{bot_id}/toggle")
async def toggle_bot(bot_id: int, request: Request, body: dict):
    bot = await get_owned_bot(bot_id, request)
    current_user = await get_current_user(request)
    action = str(body.get("action", "")).lower()
    return await _toggle_client_bot(
        bot,
        request,
        action=action,
        allow_admin_entitlement_bypass=current_user.telegram_id in ADMIN_TELEGRAM_IDS,
    )


@api_router.get("/api/bots/{bot_id}/funnel")
async def get_bot_funnel_endpoint(bot_id: int, request: Request):
    bot = await get_owned_bot(bot_id, request)
    funnel_data = bot.funnel_schema or {"version": 2, "nodes": []}
    if isinstance(funnel_data.get("nodes"), dict):
        raise HTTPException(
            status_code=409,
            detail="Эта воронка использует устаревший формат. Сохраните её заново в редакторе.",
        )
    from database.requests.tariff_rq import list_tariffs_by_bot_id
    from services.funnel_tariff_sync import hydrate_funnel_tariffs

    db_tariffs = await list_tariffs_by_bot_id(bot.id)
    hydrated = hydrate_funnel_tariffs(funnel_data, db_tariffs) or funnel_data
    response = FunnelApiResponse(
        version=hydrated.get("version", 2),
        nodes=hydrated.get("nodes", []),
        funnelComplete=getattr(bot, "funnel_complete", False),
    )
    return response.model_dump(by_alias=True)


@api_router.get("/api/bots/{bot_id}/readiness")
async def get_bot_readiness(bot_id: int, request: Request):
    """Expose the same launch decision used by the activation endpoint."""
    bot = await get_owned_bot(bot_id, request)
    is_ready, reasons = await _readiness_for_bot(bot)
    return {
        "isReady": is_ready,
        "reasons": reasons,
        "reasonDetails": _readiness_reason_details(reasons),
        "summary": (
            format_readiness_errors(reasons)
            if not is_ready
            else "Воронка готова к запуску."
        ),
    }


@api_router.get("/api/bots/{bot_id}/quote")
async def get_bot_quote(bot_id: int, request: Request):
    """Return the server-authoritative v1 quote without enabling checkout."""
    bot = await get_owned_bot(bot_id, request)
    quote = _quote_for_bot(bot)
    return {
        "scenarioType": quote.scenario_type,
        "platforms": list(quote.platforms),
        "currency": quote.currency,
        "lineItems": [
            {"code": item.code, "amountMinor": item.amount_minor}
            for item in quote.line_items
        ],
        "subtotalMinor": quote.subtotal_minor,
        "totalMinor": quote.total_minor,
        "checkoutAvailable": quote.checkout_available,
    }


@api_router.post("/api/bots/{bot_id}/chat-delivery/verify")
async def verify_chat_delivery_endpoint(
    bot_id: int, request: Request, body: ChatDeliveryVerifyRequest
):
    bot = await get_owned_bot(bot_id, request)
    connected_chats = await list_connected_chats(bot_id)
    if str(body.chat_id).strip() not in {chat.chat_id for chat in connected_chats}:
        raise HTTPException(
            status_code=422,
            detail="Выберите канал или группу из списка, подключённого через /connect.",
        )
    if getattr(bot, "platform", None) == "max":
        from services.max_access import verify_groups
        try:
            await verify_groups(bot, [body.chat_id])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        group = next(c for c in connected_chats if c.chat_id == str(body.chat_id).strip())
        return {"status": "ok", "chatTitle": group.title, "chatType": "group"}
    try:
        chat = await verify_chat_delivery(
            bot, body.chat_id, body.access_mode, request.app.state.session
        )
    except ChatAccessError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "status": "ok",
        "chatTitle": chat.title or str(chat.id),
        "chatType": chat.type,
    }


@api_router.get("/api/bots/{bot_id}/connected-chats")
async def get_connected_chats_endpoint(bot_id: int, request: Request):
    bot_config = await get_owned_bot(bot_id, request)
    chats = await list_connected_chats(bot_id)
    if getattr(bot_config, "platform", None) == "max":
        return {"chats": [
            {"id": str(c.id), "chatId": c.chat_id, "title": c.title, "chatType": "group"}
            for c in chats if c.chat_type in ("chat", "group", "supergroup")
        ]}

    if not bot_config.bot_token_enc:
        return {"chats": []}

    # Live verification
    from aiogram import Bot
    from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest
    from services.security import crypto

    token = crypto.decrypt(bot_config.bot_token_enc)
    telegram_bot = Bot(token=token, session=request.app.state.session)

    verified_chats = []
    for chat in chats:
        try:
            member = await telegram_bot.get_chat_member(chat.chat_id, telegram_bot.id)
            if member.status in ("left", "kicked"):
                await delete_connected_chat(bot_id, chat.chat_id)
            else:
                verified_chats.append(chat)
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            # Bot was kicked, or chat no longer exists/is inaccessible
            logger.warning(
                "Auto-removing connected chat %s for bot %s due to Telegram error: %s",
                chat.chat_id,
                bot_id,
                e,
            )
            await delete_connected_chat(bot_id, chat.chat_id)
        except Exception:
            # For network timeouts or other errors, assume it's still connected
            verified_chats.append(chat)

    return {
        "chats": [
            {
                "id": str(chat.id),
                "chatId": chat.chat_id,
                "title": chat.title,
                "chatType": chat.chat_type,
            }
            for chat in verified_chats
        ]
    }


@api_router.delete("/api/bots/{bot_id}/connected-chats/{chat_id}")
async def delete_connected_chat_endpoint(bot_id: int, chat_id: str, request: Request):
    await get_owned_bot(bot_id, request)
    success = await delete_connected_chat(bot_id, chat_id)
    if not success:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return {"status": "ok"}


# =====================================================================
# TARIFFS & DELIVERABLES ENDPOINTS
# =====================================================================

MAX_TARIFF_FILE_SIZE = 100 * 1024 * 1024  # 100 MB


@api_router.get("/api/bots/{bot_id}/tariffs", response_model=TariffListResponse)
async def list_bot_tariffs_endpoint(bot_id: int, request: Request):
    """List all tariffs configured for a bot, along with summary statistics."""
    bot = await get_owned_bot(bot_id, request)
    tariffs = await list_tariffs_by_bot_id(bot_id)
    paid_leads_by_tariff = await get_tariff_paying_lead_counts(bot_id, [t.id for t in tariffs])
    stats = await get_tariff_summary_stats(bot_id)

    # Determine which tariffs are actually present in the bot's payment funnel step
    funnel_data = getattr(bot, "funnel_schema", None) or {}
    nodes = funnel_data.get("nodes") or []
    funnel_tariff_ids: set[str] = set()
    has_payment_node = False
    for node in nodes:
        if isinstance(node, dict) and node.get("id") == "payment":
            has_payment_node = True
            node_tariffs = node.get("tariffs") or []
            for t_item in node_tariffs:
                if isinstance(t_item, dict) and t_item.get("id"):
                    funnel_tariff_ids.add(str(t_item["id"]))

    tariff_responses = []
    active_in_funnel_count = 0
    for t in tariffs:
        resp = TariffApiResponse.from_orm_tariff(
            t, unique_paying_leads=paid_leads_by_tariff.get(str(t.id), 0)
        )
        # If the bot has a payment node configured, presence in payment node determines active in funnel
        if has_payment_node:
            resp.is_active_in_funnel = (str(t.id) in funnel_tariff_ids) and resp.is_active
        else:
            resp.is_active_in_funnel = resp.is_active
        if resp.is_active_in_funnel:
            active_in_funnel_count += 1
        tariff_responses.append(resp.model_dump(by_alias=True))

    return {
        "tariffs": tariff_responses,
        "total": len(tariffs),
        "stats": {
            "totalTariffs": stats["total_tariffs"],
            "totalCount": stats["total_tariffs"],
            "activeCount": stats["active_count"],
            "activeInFunnelCount": active_in_funnel_count,
            "totalBuyers": stats["total_buyers"],
            "buyersCount": stats["total_buyers"],
            "uniquePayingLeads": stats["unique_paying_leads"],
            "totalRevenue": float(stats["total_revenue"]),
        },
    }


@api_router.get("/api/bots/{bot_id}/tariffs/stats", response_model=TariffStatsResponse)
@api_router.get(
    "/api/bots/{bot_id}/tariffs/summary", response_model=TariffStatsResponse
)
async def get_bot_tariffs_stats_endpoint(bot_id: int, request: Request):
    """Return summary statistics for bot tariffs (total, active, buyers, revenue)."""
    await get_owned_bot(bot_id, request)
    stats = await get_tariff_summary_stats(bot_id)
    return {
        "totalTariffs": stats["total_tariffs"],
        "totalCount": stats["total_tariffs"],
        "activeCount": stats["active_count"],
        "activeInFunnelCount": stats["active_count"],
        "totalBuyers": stats["total_buyers"],
        "buyersCount": stats["total_buyers"],
        "uniquePayingLeads": stats["unique_paying_leads"],
        "totalRevenue": float(stats["total_revenue"]),
    }


@api_router.post(
    "/api/bots/{bot_id}/tariffs/upload", response_model=TariffFileUploadResponse
)
@api_router.post(
    "/api/bots/{bot_id}/tariffs/upload-file", response_model=TariffFileUploadResponse
)
@api_router.post("/api/bots/{bot_id}/upload", response_model=TariffFileUploadResponse)
async def upload_tariff_deliverable_file_endpoint(
    bot_id: int,
    request: Request,
    file: UploadFile = File(...),
):
    """Upload any file type as a deliverable for a tariff (up to 100MB)."""
    await get_owned_bot(bot_id, request)

    payload = await file.read(MAX_TARIFF_FILE_SIZE + 1)
    if not payload:
        raise HTTPException(status_code=400, detail="Файл пуст.")
    if len(payload) > MAX_TARIFF_FILE_SIZE:
        raise HTTPException(
            status_code=413, detail="Размер файла не должен превышать 100 МБ."
        )

    file_uuid = uuid.uuid4()
    orig_name = file.filename or "deliverable_file"
    base_name = os.path.basename(orig_name).replace(" ", "_")
    safe_name = f"{file_uuid.hex[:12]}_{base_name}"

    upload_dir = Path(__file__).resolve().parent / "uploads" / "tariffs" / str(bot_id)
    upload_dir.mkdir(parents=True, exist_ok=True)
    target_path = upload_dir / safe_name

    with open(target_path, "wb") as f:
        f.write(payload)

    rel_path = f"/uploads/tariffs/{bot_id}/{safe_name}"
    return {
        "id": str(file_uuid),
        "path": rel_path,
        "filePath": rel_path,
        "url": rel_path,
        "fileUrl": rel_path,
        "filename": orig_name,
        "fileName": orig_name,
        "originalName": orig_name,
        "size": len(payload),
        "sizeBytes": len(payload),
    }


@api_router.get("/api/bots/{bot_id}/tariffs/files/{filename}")
async def get_tariff_deliverable_file_endpoint(
    bot_id: int,
    filename: str,
    request: Request,
):
    """Download a previously uploaded tariff deliverable file."""
    await get_owned_bot(bot_id, request)
    safe_filename = os.path.basename(filename)
    file_path = (
        Path(__file__).resolve().parent
        / "uploads"
        / "tariffs"
        / str(bot_id)
        / safe_filename
    )
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден.")
    return FileResponse(path=file_path, filename=safe_filename)


async def _owned_tariff_assets(bot, items):
    """Only keep opaque refs issued by this bot. Never accept a client-supplied media location."""
    from database.requests.media_rq import get_bot_media_asset

    if items is None:
        return None
    if len(items) > 10:
        raise HTTPException(422, "Можно прикрепить до 10 файлов.")
    result, seen = [], set()
    for item in items:
        try:
            asset_id = UUID(str(item.get("mediaAssetId") or item.get("media_asset_id")))
        except (TypeError, ValueError):
            raise HTTPException(422, "Загрузите вложение тарифа заново.") from None
        asset = await get_bot_media_asset(bot.id, asset_id)
        if not asset or not asset.node_id.startswith(("tariff:", "payment:tariff:")):
            raise HTTPException(422, "Вложение тарифа недоступно для этого бота.")
        if asset_id in seen:
            continue
        seen.add(asset_id)
        max_ref = asset.telegram_file_id.startswith("max:")
        if max_ref != (bot.platform == "max") or (max_ref and asset.media_type != "photo"):
            raise HTTPException(422, "Загрузите вложение для выбранного мессенджера.")
        result.append({"mediaAssetId": str(asset.id), "mediaType": asset.media_type,
                       "mediaFileId": f"max:{asset.id}" if max_ref else asset.telegram_file_id,
                       "fileName": asset.file_name})
    return result


@api_router.post("/api/bots/{bot_id}/tariffs", response_model=TariffApiResponse)
async def create_tariff_endpoint(
    bot_id: int,
    request: Request,
    body: TariffCreateRequest,
):
    """Create a new tariff belonging to the user's bot."""
    bot = await get_owned_bot(bot_id, request)

    deliverables_data = [d.model_dump(by_alias=True) for d in body.deliverables]
    tariff = await create_tariff(
        bot_id=bot_id,
        name=body.name,
        description=body.description,
        price=body.price,
        old_price=body.old_price,
        payment_type=body.payment_type,
        recurring_period=body.recurring_period,
        sales_mode=body.sales_mode,
        manager_url=body.manager_url,
        button_text=body.button_text,
        is_active=body.is_active,
        deliverables=deliverables_data,
        media_assets=await _owned_tariff_assets(bot, body.media_assets),
    )
    return TariffApiResponse.from_orm_tariff(tariff).model_dump(by_alias=True)


@api_router.get(
    "/api/bots/{bot_id}/tariffs/{tariff_id}", response_model=TariffApiResponse
)
async def get_tariff_endpoint(
    bot_id: int,
    tariff_id: str,
    request: Request,
):
    """Get a single tariff by ID, ensuring it belongs to the user's bot."""
    await get_owned_bot(bot_id, request)
    tariff = await get_tariff_by_id(tariff_id)
    if not tariff or tariff.bot_id != bot_id:
        raise HTTPException(status_code=404, detail="Тариф не найден")
    paid_leads = await get_tariff_paying_lead_counts(bot_id, [tariff.id])
    return TariffApiResponse.from_orm_tariff(
        tariff, unique_paying_leads=paid_leads.get(str(tariff.id), 0)
    ).model_dump(by_alias=True)


@api_router.put(
    "/api/bots/{bot_id}/tariffs/{tariff_id}", response_model=TariffApiResponse
)
async def update_tariff_endpoint(
    bot_id: int,
    tariff_id: str,
    request: Request,
    body: TariffUpdateRequest,
):
    """Update a tariff, ensuring it belongs to the user's bot."""
    bot = await get_owned_bot(bot_id, request)
    tariff = await get_tariff_by_id(tariff_id)
    if not tariff or tariff.bot_id != bot_id:
        raise HTTPException(status_code=404, detail="Тариф не найден")

    paid_leads = await get_tariff_paying_lead_counts(bot_id, [tariff.id])
    deliverables_data = (
        [d.model_dump(by_alias=True) for d in body.deliverables]
        if body.deliverables is not None
        else None
    )
    updated = await update_tariff(
        tariff.id,
        name=body.name,
        description=body.description,
        price=body.price,
        old_price=body.old_price,
        payment_type=body.payment_type,
        recurring_period=body.recurring_period,
        sales_mode=body.sales_mode,
        manager_url=body.manager_url,
        button_text=body.button_text,
        is_active=body.is_active,
        deliverables=deliverables_data,
        media_assets=await _owned_tariff_assets(bot, body.media_assets),
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Тариф не найден")

    try:
        await sync_tariff_to_funnel(bot_id, updated, replace_offer_media=body.media_assets is not None)
    except Exception as exc:
        logger.warning("Не удалось синхронизировать тариф с воронкой: %s", exc)

    return TariffApiResponse.from_orm_tariff(
        updated, unique_paying_leads=paid_leads.get(str(updated.id), 0)
    ).model_dump(by_alias=True)


@api_router.delete("/api/bots/{bot_id}/tariffs/{tariff_id}")
async def delete_tariff_endpoint(
    bot_id: int,
    tariff_id: str,
    request: Request,
):
    """Delete a tariff, ensuring it belongs to the user's bot."""
    await get_owned_bot(bot_id, request)
    tariff = await get_tariff_by_id(tariff_id)
    if not tariff or tariff.bot_id != bot_id:
        raise HTTPException(status_code=404, detail="Тариф не найден")

    await delete_tariff(tariff.id)

    try:
        await remove_tariff_from_funnel(bot_id, tariff.id)
    except Exception as exc:
        logger.warning("Не удалось удалить тариф из воронки: %s", exc)

    return {
        "status": "ok",
        "message": "Тариф снят с продажи. Действующие подписки сохраняются.",
        "tariffId": str(tariff.id),
    }




@api_router.put("/api/bots/{bot_id}/funnel")
@api_router.post("/api/bots/{bot_id}/funnel")
async def save_bot_funnel_endpoint(
    bot_id: int, request: Request, body: FunnelUpdateApiRequest
):
    bot = await get_owned_bot(bot_id, request)
    schema_to_save = body.as_schema().model_dump(by_alias=True)
    logger.info(
        "Сохранение воронки: bot_id=%s, nodes=%s, requested_complete=%s",
        bot_id,
        len(body.nodes),
        body.funnel_complete,
    )

    # Synchronize Tariff.is_active in DB based on tariffs selected in payment node
    payment_node = next((n for n in body.nodes if n.id == "payment"), None)
    if payment_node and getattr(payment_node, "tariffs", None):
        active_tariff_ids = {str(t.id) for t in payment_node.tariffs if getattr(t, "id", None)}
        if active_tariff_ids:
            try:
                await sync_funnel_tariffs_to_db(bot_id, active_tariff_ids)
            except Exception as exc:
                logger.warning("Не удалось синхронизировать активность тарифов: %s", exc)

    connected_chats = await list_connected_chats(bot_id)
    bot_tariffs = await _tariffs_for_bot(bot)
    readiness = evaluate_funnel_readiness(
        schema_to_save,
        has_payment_provider=bool(bot.payment_provider),
        has_payment_credentials=bool(bot.payment_creds_enc),
        connected_chat_ids={chat.chat_id for chat in connected_chats},
        bot_tariffs=bot_tariffs,
        platform=getattr(bot, "platform", "telegram"),
    )
    # The old flag is accepted for API compatibility but is no longer trusted.
    saved_bot = await update_bot_funnel(bot_id, schema_to_save, readiness.is_ready)
    stopped = False
    if saved_bot and saved_bot.status == "active" and not readiness.is_ready:
        await bot_lifecycle_service.transition(saved_bot, "paused", reason="readiness")
        await set_bot_lifecycle_state(
            bot_id, saved_bot.lifecycle_status, saved_bot.pause_reason
        )
        stopped = True
    elif (
        saved_bot and saved_bot.status == "draft" and readiness.is_ready
        and not await _missing_max_connection(saved_bot)
    ):
        await bot_lifecycle_service.transition(saved_bot, "ready")
        saved_bot = await set_bot_lifecycle_state(
            bot_id, saved_bot.lifecycle_status, saved_bot.pause_reason
        )
    logger.info(
        "Воронка сохранена: bot_id=%s, ready=%s, stopped=%s, reasons=%s",
        bot_id,
        readiness.is_ready,
        stopped,
        len(readiness.reasons),
    )
    response = FunnelApiResponse(
        version=body.version,
        nodes=body.nodes,
        funnelComplete=body.funnel_complete,
    )
    return {
        "status": "ok",
        "message": "Воронка сохранена",
        "funnelComplete": readiness.is_ready,
        "readinessReasons": list(readiness.reasons),
        "readinessSummary": "Воронка сохранена",
        "botStatus": "draft" if stopped else getattr(saved_bot, "status", bot.status),
        "stopped": stopped,
    }


@api_router.post("/api/bots/{bot_id}/media-sync")
async def sync_bot_media(bot_id: int, request: Request):
    bot = await get_owned_bot(bot_id, request)
    if getattr(bot, "platform", "telegram") != "telegram":
        raise HTTPException(409, "Синхронизация через /start доступна только в Telegram.")
    await set_media_sync_done(bot.id, True)

    current_user = getattr(request.state, "user", None)
    owner_tg_id = getattr(getattr(bot, "owner", None), "telegram_id", None)
    current_tg_id = getattr(current_user, "telegram_id", None) if current_user else None

    if owner_tg_id:
        event_bus.publish_user(
            owner_tg_id,
            "bot:media_sync_done",
            {"botId": bot_id, "mediaSyncDone": True},
        )
    if current_tg_id and current_tg_id != owner_tg_id:
        event_bus.publish_user(
            current_tg_id,
            "bot:media_sync_done",
            {"botId": bot_id, "mediaSyncDone": True},
        )
    await event_bus.publish_bot(
        bot_id,
        "bot:media_sync_done",
        {"botId": bot_id, "mediaSyncDone": True},
    )
    return {
        "status": "ok",
        "message": "Синхронизация медиа выполнена",
        "mediaSyncDone": True,
    }


async def _check_tariff_upload_target(bot, node_id):
    target_id = node_id.removeprefix("payment:tariff:") if node_id.startswith("payment:tariff:") else node_id.removeprefix("tariff:")
    if target_id == "new":
        return
    tariff = await get_tariff_by_id(target_id)
    if not tariff or tariff.bot_id != bot.id:
        raise HTTPException(404, "Тариф не найден.")


@api_router.post("/api/bots/{bot_id}/media")
async def upload_bot_media(
    bot_id: int,
    request: Request,
    node_id: str,
    file: UploadFile = File(...),
):
    """Store a platform media reference without retaining raw uploads."""
    bot = await get_owned_bot(bot_id, request)
    is_max = bot.platform == "max"
    if not bot.media_sync_done:
        if is_max:
            raise HTTPException(409, "Подключите бота MAX в разделе «Интеграции».")
        raise HTTPException(
            status_code=409,
            detail="Сначала нажмите /start в созданном боте для синхронизации.",
        )
    filename = (file.filename or "").lower()
    ext = filename.rsplit(".", 1)[-1] if "." in filename else ""
    blocked_extensions = {
        "exe", "bat", "cmd", "sh", "php", "js", "mjs", "py", "vbs", "msi",
        "dll", "com", "scr", "jar", "apk", "bin", "iso", "dmg", "svg", "html", "htm",
    }
    if ext in blocked_extensions:
        raise HTTPException(
            status_code=415,
            detail=f"Загрузка файлов формата .{ext} запрещена в целях безопасности.",
        )

    content_type = (file.content_type or "").lower()
    is_video_ext = ext in {"mp4", "mov", "webm", "avi", "mkv"}
    is_photo_ext = ext in {"jpg", "jpeg", "png", "webp", "gif", "heic"}
    if content_type.startswith("image/") or is_photo_ext:
        media_type = "photo"
    elif content_type.startswith("video/") or is_video_ext:
        media_type = "video"
    else:
        media_type = "document" if (content_type or ext) else None
    if not media_type:
        raise HTTPException(status_code=415, detail="Не удалось определить тип файла.")
    # Медиа рассылки не принадлежит узлу воронки: это самостоятельный ассет бота,
    # который затем передаётся в media_asset_ids конкретной рассылки.
    is_broadcast_media = node_id == BROADCAST_MEDIA_NODE_ID
    native_kind = None
    if is_broadcast_media and not is_max and media_type == "document":
        raise HTTPException(
            status_code=415,
            detail="В рассылке можно отправить только фото или видео.",
        )
    # Tariff uploads are drafts. Persist the selection only on tariff Save, never on upload.
    is_tariff_media = node_id.startswith(("tariff:", "payment:tariff:"))
    if is_tariff_media:
        await _check_tariff_upload_target(bot, node_id)
        if is_max:
            if media_type != "photo":
                raise HTTPException(415, "MAX: выберите фото JPG или PNG.")
            payload = await file.read(10 * 1024 * 1024 + 1)
            if not payload or len(payload) > 10 * 1024 * 1024:
                raise HTTPException(413, "MAX: фото должно быть не больше 10 МБ.")
            current, asset, ref = await _store_max_photo(bot, node_id, payload, file)
            await _check_tariff_upload_target(current, node_id)
            return {"id": str(asset.id), "nodeId": node_id, "mediaType": "photo", "fileId": ref}
    else:
        schema = dict(bot.funnel_schema or {})
        nodes = list(schema.get("nodes") or [])
        target_node = (
            None
            if is_broadcast_media
            else next((node for node in nodes if isinstance(node, dict) and node.get("id") == node_id), None)
        )
        if not is_broadcast_media and target_node is None:
            raise HTTPException(status_code=404, detail="Блок воронки не найден")
        if is_max:
            is_step = isinstance(target_node, dict) and (
                node_id in {"start", "node_start"} or target_node.get("kind") in {"message", "reminder"}
            )
            if not (is_broadcast_media or is_step or node_id == "payment"):
                raise HTTPException(415, "Для этого блока вложение MAX недоступно.")
            if media_type != "photo":
                from services.max_media_upload import classify_media
                if not (is_broadcast_media or is_step) or node_id=="payment":
                    raise HTTPException(415, "MAX: в этом блоке можно прикрепить только фото JPG или PNG.")
                try:
                    native_kind, _ = classify_media(file.filename or "", content_type)
                except ValueError:
                    raise HTTPException(415, "MAX: выберите JPG, PNG, MP4, MP3, PDF или TXT.") from None
                if native_kind == "audio" and not is_broadcast_media:
                    raise HTTPException(415, "MAX: аудио доступно в рассылке без кнопки.")
            if is_step:
                from services.max_media_scope import checked_combo, node_attachments
                try:
                    typed = await node_attachments(bot.id, target_node)
                    checked_combo(typed + [(native_kind or "image", "new")], keyboard=True)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from None
    payload = await file.read((10 if is_max else 50) * 1024 * 1024 + 1)
    if is_max and (not payload or len(payload) > 10 * 1024 * 1024):
        raise HTTPException(status_code=413, detail="MAX: файл должен быть не больше 10 МБ.")
    if not payload or len(payload) > 50 * 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail="Размер файла превышает лимит прямой отправки Telegram (50 МБ). Загрузите файл напрямую через бота.",
        )

    from aiogram import Bot
    from aiogram.types import BufferedInputFile
    from database.requests.media_rq import create_media_asset

    if is_max:
        if is_broadcast_media:
            _, asset, ref = await _store_max_asset(bot, node_id, payload, file, native_kind=native_kind)
            return {"id": str(asset.id), "nodeId": node_id, "mediaType": _editor_media_type(asset.media_type),
                    "fileId": ref}
        return await _save_max_funnel_photo(bot, node_id, payload, file, native_kind=native_kind)

    telegram_bot = Bot(
        token=crypto.decrypt(bot.bot_token_enc), session=request.app.state.session
    )
    sent_message = None
    successful_chat_id = None
    thumbnail_file_id = None

    current_user = getattr(request.state, "user", None)
    current_tg_id = getattr(current_user, "telegram_id", None) if current_user else None
    owner_tg_id = getattr(getattr(bot, "owner", None), "telegram_id", None)

    candidate_chat_ids = []
    if current_tg_id:
        candidate_chat_ids.append(current_tg_id)
    if owner_tg_id and owner_tg_id not in candidate_chat_ids:
        candidate_chat_ids.append(owner_tg_id)

    try:
        last_error = None
        for chat_id in candidate_chat_ids:
            try:
                upload = BufferedInputFile(
                    payload, filename=file.filename or f"{node_id}.{media_type}"
                )
                if media_type == "photo":
                    sent_message = await telegram_bot.send_photo(
                        chat_id, upload, disable_notification=True
                    )
                    telegram_file_id = sent_message.photo[-1].file_id
                elif media_type == "video":
                    try:
                        sent_message = await telegram_bot.send_video(
                            chat_id, upload, disable_notification=True, supports_streaming=True
                        )
                        telegram_file_id = sent_message.video.file_id
                        if sent_message.video and sent_message.video.thumbnail:
                            thumbnail_file_id = sent_message.video.thumbnail.file_id
                    except Exception as vid_err:
                        logger.warning(
                            "send_video не удался (%s), загружаем как документ...", vid_err
                        )
                        upload = BufferedInputFile(
                            payload, filename=file.filename or f"{node_id}.mp4"
                        )
                        sent_message = await telegram_bot.send_document(
                            chat_id, upload, disable_notification=True
                        )
                        telegram_file_id = sent_message.document.file_id
                        media_type = "document"
                else:
                    sent_message = await telegram_bot.send_document(
                        chat_id, upload, disable_notification=True
                    )
                    telegram_file_id = sent_message.document.file_id
                successful_chat_id = chat_id
                break
            except Exception as e:
                last_error = e
                logger.info(
                    "Попытка отправить временное медиа в chat_id=%s не удалась: %s",
                    chat_id,
                    e,
                )
                continue

        if sent_message is None:
            if last_error:
                raise last_error
            raise HTTPException(
                status_code=400,
                detail="Для загрузки медиа нажмите /start в боте (владелец или администратор).",
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Не удалось синхронизировать медиа для бота %s: %s", bot_id, exc)
        raise HTTPException(
            status_code=502,
            detail="Telegram не смог обработать файл. Убедитесь, что вы нажали /start в боте.",
        ) from exc
    finally:
        if sent_message is not None and successful_chat_id is not None:
            try:
                await telegram_bot.delete_message(
                    successful_chat_id, sent_message.message_id
                )
            except Exception as exc:
                # The file_id is already received; a failed cleanup must not discard the upload.
                logger.info(
                    "Не удалось удалить временное медиа для бота %s: %s", bot_id, exc
                )

    current_bot = await get_bot_by_id(bot.id)
    if (
        current_bot is None
        or current_bot.bot_token_enc != bot.bot_token_enc
        or current_bot.tg_bot_id != bot.tg_bot_id
        or not current_bot.media_sync_done
    ):
        raise HTTPException(
            status_code=409,
            detail="Токен или настройки бота изменились во время загрузки. Повторите загрузку файла.",
        )

    if is_tariff_media:
        await _check_tariff_upload_target(current_bot, node_id)
    current_schema = dict(current_bot.funnel_schema or {})
    current_nodes = list(current_schema.get("nodes") or [])
    current_node = None if is_broadcast_media or is_tariff_media else next(
        (node for node in current_nodes if isinstance(node, dict) and node.get("id") == node_id), None
    )
    if not is_broadcast_media and not is_tariff_media and current_node is None:
        raise HTTPException(
            status_code=409,
            detail="Воронка была изменена. Обновите страницу и повторите загрузку.",
        )

    asset = await create_media_asset(
        current_bot.id,
        node_id,
        media_type,
        telegram_file_id,
        mime_type=content_type,
        file_name=file.filename,
    )

    if thumbnail_file_id:
        try:
            await create_media_asset(
                current_bot.id,
                f"thumb:{asset.id}",
                "photo",
                thumbnail_file_id,
                mime_type="image/jpeg",
                file_name=f"thumb_{asset.id}.jpg",
            )
        except Exception as err:
            logger.warning("Не удалось сохранить thumbnail для %s: %s", asset.id, err)

    # Медиа рассылки не пишется в воронку: рассылка ссылается на ассет по id.
    if is_broadcast_media or is_tariff_media:
        return {
            "id": str(asset.id),
            "nodeId": node_id,
            "mediaType": media_type,
            "fileId": telegram_file_id,
        }

    media_target = current_node
    assert media_target is not None

    existing_asset_id = media_target.get("mediaAssetId")
    existing_file_id = media_target.get("mediaFileId")
    existing_type = media_target.get("mediaType") or "photo"

    assets_list = media_target.get("mediaAssets")
    if not isinstance(assets_list, list) or len(assets_list) == 0:
        assets_list = []
        if (
            existing_asset_id
            and existing_file_id
            and str(existing_asset_id) != str(asset.id)
        ):
            assets_list.append(
                {
                    "mediaFileId": existing_file_id,
                    "mediaAssetId": str(existing_asset_id),
                    "mediaType": existing_type,
                }
            )

    # Заменяем прежнюю одиночную запись в массиве (если была) на новую.
    assets_list = [
        a
        for a in assets_list
        if isinstance(a, dict) and str(a.get("mediaAssetId")) != str(asset.id)
    ]
    assets_list.append(
        {
            "mediaFileId": telegram_file_id,
            "mediaAssetId": str(asset.id),
            "mediaType": media_type,
            "fileName": file.filename,
            **({"thumbnailFileId": thumbnail_file_id} if thumbnail_file_id else {}),
        }
    )
    media_target["mediaAssets"] = assets_list[-10:]
    media_target["mediaFileId"] = media_target["mediaAssets"][0]["mediaFileId"]
    media_target["mediaAssetId"] = media_target["mediaAssets"][0]["mediaAssetId"]
    media_target["mediaType"] = media_target["mediaAssets"][0]["mediaType"]
    media_target["media"] = True
    current_schema["nodes"] = current_nodes
    await update_bot_funnel(current_bot.id, current_schema, current_bot.funnel_complete)
    return {
        "id": str(asset.id),
        "nodeId": node_id,
        "mediaType": media_type,
        "fileId": telegram_file_id,
        "mediaAssets": media_target["mediaAssets"],
    }


def _editor_media_type(asset_type):
    # The funnel editor models audio as a document; the persisted asset determines wire type.
    return "document" if asset_type in {"document","audio"} else asset_type


async def _store_max_photo(bot, node_id, payload, file, *, validate_current=None):
    return await _store_max_asset(bot, node_id, payload, file, validate_current=validate_current)


async def _store_max_asset(bot, node_id, payload, file, *, native_kind=None, validate_current=None):
    from database.requests.media_rq import create_media_asset
    from database.requests.max_bot_rq import get_max_bot_connection
    from services.max_access import max_client
    from services.max_api import MaxAPIError

    # Restrict uploads to recognized JPEG/PNG bytes, not just client labels.
    if native_kind:
        from services.max_media_upload import classify_media
        try:
            classified, mime = classify_media(file.filename or "", file.content_type)
            if classified != native_kind:
                raise ValueError()
        except ValueError:
            raise HTTPException(415, "Неподдерживаемый тип файла MAX.") from None
        suffix = (file.filename or "").rsplit(".",1)[-1].lower()
    elif payload.startswith(b"\xff\xd8\xff"):
        mime, suffix = "image/jpeg", "jpg"
    elif payload.startswith(b"\x89PNG\r\n\x1a\n"):
        mime, suffix = "image/png", "png"

    else:
        raise HTTPException(status_code=415, detail="MAX: выберите фото JPG или PNG.")
    connection = await get_max_bot_connection(bot.id)
    if connection is None:
        raise HTTPException(409, "Подключите бота MAX в разделе «Интеграции».")
    try:
        api = await max_client(bot.id)
        if native_kind:
            token = await api.upload_media(native_kind, payload, f"media.{suffix}", mime)
        else:
            token = await api.upload_image(payload, f"photo.{suffix}", mime)
    except ValueError:
        raise HTTPException(status_code=415, detail="Проверьте формат и содержимое вложения MAX.") from None
    except (MaxAPIError, httpx.HTTPError):
        raise HTTPException(status_code=502, detail="MAX не принял вложение. Попробуйте ещё раз.") from None
    current = await get_bot_by_id(bot.id)
    after = await get_max_bot_connection(bot.id)
    if (not current or current.platform != "max" or not current.media_sync_done
            or after is None or after.max_bot_id != connection.max_bot_id):
        raise HTTPException(status_code=409, detail="Подключение MAX изменилось.")
    if validate_current is not None:
        await validate_current(current)
    storage_type = {"file":"document","video":"video","audio":"audio",None:"photo"}[native_kind]
    asset = await create_media_asset(
        bot.id, node_id, storage_type, "max:" + token,
        mime_type=mime, file_name=(file.filename or f"photo.{suffix}")[:255],
    )
    return current, asset, f"max:{asset.id}"


async def _save_max_funnel_photo(bot, node_id, payload, file, *, native_kind=None):
    async def validate_current(current):
        nodes = (current.funnel_schema or {}).get("nodes") or []
        if not any(isinstance(n, dict) and n.get("id") == node_id for n in nodes):
            raise HTTPException(status_code=409, detail="Воронка изменилась. Повторите загрузку.")

        if node_id != "payment":
            from services.max_media_scope import node_attachments, checked_combo
            node = next(n for n in nodes if isinstance(n, dict) and n.get("id")==node_id)
            try:
                checked_combo([*(await node_attachments(bot.id,node)), (native_kind or "image","new")], keyboard=True)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None

    current, asset, ref = await _store_max_asset(
        bot, node_id, payload, file, native_kind=native_kind, validate_current=validate_current,
    )
    schema = dict(current.funnel_schema or {})
    nodes = list(schema.get("nodes") or [])
    node = next(n for n in nodes if isinstance(n, dict) and n.get("id") == node_id)
    assets = [
        item for item in (node.get("mediaAssets") or [])
        if isinstance(item, dict) and str(item.get("mediaFileId", "")).startswith("max:")
    ]
    editor_type = {"file":"document","video":"video","audio":"document",None:"photo"}[native_kind]
    assets.append({
        "mediaAssetId": str(asset.id), "mediaFileId": ref, "mediaType": editor_type,
        "fileName": asset.file_name,
    })
    assets = assets[-10:]
    node.update(media=True, mediaAssetId=assets[0]["mediaAssetId"],
                mediaFileId=assets[0]["mediaFileId"], mediaType=assets[0]["mediaType"], mediaAssets=assets)
    schema["nodes"] = nodes
    await update_bot_funnel(bot.id, schema, current.funnel_complete)
    return {
        "id": str(asset.id), "nodeId": node_id, "mediaType": editor_type,
        "fileId": ref, "mediaAssets": assets,
    }


@api_router.post("/api/bots/{bot_id}/media-upload-session")
async def create_large_media_session(bot_id: int, request: Request):
    """Create a temporary session for uploading large media via the user's Telegram bot."""
    bot = await get_owned_bot(bot_id, request)
    if getattr(bot, "platform", "telegram") != "telegram":
        raise HTTPException(409, "Загрузка через бота доступна только в Telegram.")
    current_user = None
    try:
        current_user = await get_current_user(request)
    except Exception:
        current_user = None
    body = await request.json()
    node_id = (body.get("node_id") or "").strip()
    if not node_id:
        raise HTTPException(status_code=422, detail="node_id обязателен")

    if node_id.startswith(("tariff:", "payment:tariff:")):
        await _check_tariff_upload_target(bot, node_id)

    bot_username = (bot.username or "").lstrip("@")
    tg_bot_id = bot.tg_bot_id or 0
    if not tg_bot_id and bot.bot_token_enc:
        try:
            token = crypto.decrypt(bot.bot_token_enc)
            token_bot_id = int(token.split(":", 1)[0])
            tg_bot_id = token_bot_id
            from database.requests.bot_rq import update_bot_config
            await update_bot_config(bot.id, tg_bot_id=token_bot_id)
        except Exception:
            pass

    if not bot_username and bot.bot_token_enc:
        try:
            from aiogram import Bot

            token = crypto.decrypt(bot.bot_token_enc)
            temp_bot = Bot(token=token, session=request.app.state.session)
            me = await temp_bot.get_me()
            if me and me.username:
                bot_username = me.username.lstrip("@")
                tg_bot_id = me.id
                from database.requests.bot_rq import update_bot_config

                await update_bot_config(bot.id, username=bot_username, tg_bot_id=tg_bot_id)
        except Exception as exc:
            logger.warning(
                "Не удалось определить username бота %s через Telegram API: %s",
                bot.id,
                exc,
            )

    if not bot_username:
        raise HTTPException(
            status_code=400,
            detail="Не удалось определить username бота. Убедитесь, что токен бота указан и валиден.",
        )

    from services.media_upload_session import (
        create_upload_session,
        get_node_human_title,
    )

    node_title = get_node_human_title(node_id, bot.funnel_schema)
    bot_owner_tg_id = getattr(getattr(bot, "owner", None), "telegram_id", None)
    uploader_tg_id = getattr(current_user, "telegram_id", None) or getattr(current_user, "id", None)
    owner_tg_id = bot_owner_tg_id or uploader_tg_id or bot.owner_id
    session = create_upload_session(
        bot_id=bot.id,
        tg_bot_id=tg_bot_id,
        owner_tg_id=owner_tg_id,
        node_id=node_id,
        node_title=node_title,
        uploader_tg_id=uploader_tg_id,
    )
    return {
        "sessionId": session.id,
        "botUsername": bot_username,
        "deepLink": f"https://t.me/{bot_username}?start=up_{session.id}",
        "nodeTitle": session.node_title,
    }


@api_router.get("/api/bots/{bot_id}/media-upload-session/{session_id}")
async def get_large_media_session_status(
    bot_id: int, session_id: str, request: Request
):
    """Check status and newly uploaded assets of a large media upload session."""
    bot = await get_owned_bot(bot_id, request)
    from services.media_upload_session import get_upload_session

    session = get_upload_session(session_id)
    if not session or session.bot_id != bot.id:
        return {
            "sessionId": session_id,
            "nodeId": "",
            "isCompleted": True,
            "isCancelled": False,
            "mediaAssets": [],
        }
    return {
        "sessionId": session.id,
        "nodeId": session.node_id,
        "isCompleted": session.is_completed,
        "isCancelled": session.is_cancelled,
        "mediaAssets": session.media_assets,
    }


@api_router.get("/api/bots/{bot_id}/media/{asset_id}/preview")
async def get_bot_media_preview(bot_id: int, asset_id: UUID, request: Request):
    """Stream a saved Telegram file for the owner's Mini App preview only."""
    bot = await get_owned_bot(bot_id, request)
    from aiogram import Bot
    from database.requests.media_rq import (
        get_bot_media_asset,
        get_thumbnail_media_asset,
    )

    asset = await get_bot_media_asset(bot.id, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Файл не найден для этого бота.")

    if bot.platform == "max":
        raise HTTPException(status_code=404, detail="Фото MAX доступно при отправке в бот.")

    thumb_asset = None
    if asset.media_type == "video":
        thumb_asset = await get_thumbnail_media_asset(bot.id, asset.id)

    target_asset = thumb_asset if thumb_asset else asset

    try:
        telegram_bot = Bot(
            token=crypto.decrypt(bot.bot_token_enc), session=request.app.state.session
        )
        telegram_file = await telegram_bot.get_file(target_asset.telegram_file_id)
        payload = io.BytesIO()
        await telegram_bot.download_file(telegram_file.file_path, destination=payload)
    except Exception as exc:
        logger.warning("Не удалось получить preview медиа %s: %s", asset_id, exc)
        raise HTTPException(
            status_code=502, detail="Не удалось получить файл из Telegram."
        ) from exc

    headers = {
        "Cache-Control": "private, max-age=300",
        "Access-Control-Expose-Headers": "X-File-Name, X-Media-Type, Content-Disposition",
    }
    if target_asset.file_name:
        import urllib.parse
        encoded_name = urllib.parse.quote(target_asset.file_name)
        headers["Content-Disposition"] = f"inline; filename*=UTF-8''{encoded_name}"
        headers["X-File-Name"] = encoded_name
    if target_asset.media_type:
        headers["X-Media-Type"] = target_asset.media_type

    return Response(
        content=payload.getvalue(),
        media_type=target_asset.mime_type
        or (
            "image/jpeg"
            if thumb_asset
            else (asset.mime_type or "application/octet-stream")
        ),
        headers=headers,
    )


@api_router.post("/api/bots/{bot_id}/offer-file")
async def upload_offer_file(
    bot_id: int, request: Request, file: UploadFile = File(...)
):
    """Сохраняет file_id оферты (PDF/DOCX). Сам файл на сервере не хранится."""
    import secrets

    from aiogram import Bot
    from aiogram.types import BufferedInputFile
    from services import offer_document as offer_doc

    bot = await get_owned_bot(bot_id, request)
    if not bot.media_sync_done:
        raise HTTPException(
            status_code=409,
            detail="Сначала нажмите /start в созданном боте для синхронизации.",
        )
    kind = offer_doc.detect_offer_kind(file.filename, file.content_type)
    if not kind:
        raise HTTPException(
            status_code=415,
            detail="Оферту можно загрузить в формате PDF, DOCX, DOC, RTF, ODT или TXT.",
        )
    payload = await file.read(offer_doc.MAX_OFFER_BYTES + 1)
    if not payload or len(payload) > offer_doc.MAX_OFFER_BYTES:
        raise HTTPException(status_code=413, detail="Размер файла не должен превышать 20 МБ.")
    try:
        offer_doc.validate_offer_payload(kind, payload)
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc))

    telegram_bot = Bot(
        token=crypto.decrypt(bot.bot_token_enc), session=request.app.state.session
    )
    current_user = getattr(request.state, "user", None)
    candidates: list[int] = []
    for tg_id in (
        getattr(current_user, "telegram_id", None),
        getattr(getattr(bot, "owner", None), "telegram_id", None),
    ):
        if tg_id and tg_id not in candidates:
            candidates.append(tg_id)

    filename = (file.filename or f"offer.{kind}")[:255]
    sent = None
    chat_id_used = None
    for chat_id in candidates:
        try:
            sent = await telegram_bot.send_document(
                chat_id,
                BufferedInputFile(payload, filename=filename),
                disable_notification=True,
            )
            chat_id_used = chat_id
            break
        except Exception as exc:
            logger.info("Оферта: отправка в chat_id=%s не удалась: %s", chat_id, exc)
    if sent is None or not sent.document:
        raise HTTPException(
            status_code=502,
            detail="Telegram не принял файл. Убедитесь, что вы нажали /start в боте.",
        )
    file_id = sent.document.file_id
    try:
        await telegram_bot.delete_message(chat_id_used, sent.message_id)
    except Exception as exc:
        logger.info("Оферта: не удалось удалить временное сообщение: %s", exc)

    current = await get_bot_by_id(bot.id)
    if current is None or current.bot_token_enc != bot.bot_token_enc:
        raise HTTPException(
            status_code=409, detail="Токен бота изменился во время загрузки. Повторите."
        )
    if bot.offer_slug:
        offer_doc.cache_drop(bot.offer_slug)
    # При каждой загрузке генерируем НОВЫЙ slug:
    # это гарантирует сброс кэша браузера и мгновенную смену документа у клиентов.
    new_slug = secrets.token_urlsafe(18)
    updated = await update_bot_config(
        bot.id,
        offer_url=None,  # Выбирается что-то одно: сбрасываем ссылку
        offer_file_id=file_id,
        offer_file_name=filename,
        offer_file_mime=offer_doc.get_mime_for_kind(kind),
        offer_slug=new_slug,
    )
    resp = BotApiResponse.from_orm_bot(updated or bot, TG_WEBHOOK_URL, WEBHOOK_URL)
    return resp.model_dump(by_alias=True)


@api_router.delete("/api/bots/{bot_id}/offer")
@api_router.delete("/api/bots/{bot_id}/offer-file")
async def delete_offer_file(bot_id: int, request: Request):
    from services import offer_document as offer_doc

    bot = await get_owned_bot(bot_id, request)
    if bot.offer_slug:
        offer_doc.cache_drop(bot.offer_slug)
    updated = await update_bot_config(
        bot.id,
        offer_url=None,
        offer_file_id=None,
        offer_file_name=None,
        offer_file_mime=None,
        offer_slug=None,
    )
    resp = BotApiResponse.from_orm_bot(updated or bot, TG_WEBHOOK_URL, WEBHOOK_URL)
    return resp.model_dump(by_alias=True)


PLATFORM_OFFER_SLUGS = {
    "offer",
    "platform",
    "terms",
    "service",
    "service-offer",
    "botflow",
}


def _serve_platform_offer(format: str | None = None, download: int | None = None) -> Response:
    from pathlib import Path

    legal_dir = Path(__file__).resolve().parent / "static" / "legal"
    docx_path = legal_dir / "platform_offer.docx"
    html_path = legal_dir / "platform_offer.html"

    if (format or "").lower() == "docx" or download == 1:
        if not docx_path.exists():
            raise HTTPException(status_code=404, detail="Файл оферты не найден")
        headers = {
            "Content-Disposition": 'attachment; filename="oferta_botflow_ip_medoyan.docx"',
            "Cache-Control": "public, max-age=3600",
        }
        return Response(
            content=docx_path.read_bytes(),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers=headers,
        )

    if not html_path.exists():
        from services.build_platform_offer import build_platform_offer_html

        html_content = build_platform_offer_html()
    else:
        html_content = html_path.read_text(encoding="utf-8")

    headers = {
        "Cache-Control": "public, max-age=3600",
        "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'none'",
    }
    return Response(content=html_content, media_type="text/html; charset=utf-8", headers=headers)


@api_router.get("/offer")
@api_router.get("/api/offer")
@api_router.get("/legal/offer")
@api_router.get("/api/legal/offer")
@api_router.get("/legal/platform")
@api_router.get("/api/legal/platform")
async def get_platform_offer_direct(format: str | None = None, download: int | None = None):
    return _serve_platform_offer(format=format, download=download)


@api_router.get("/legal/{slug}")
@api_router.get("/api/legal/{slug}")
async def get_public_offer(
    slug: str,
    request: Request,
    format: str | None = None,
    download: int | None = None,
):
    """Публичная оферта: для 'offer'/'platform' отдаёт оферту сервиса, для бота — оферту клиента."""
    if slug.lower() in PLATFORM_OFFER_SLUGS:
        return _serve_platform_offer(format=format, download=download)
    """Публичная оферта бота: slug случайный и привязан к одному боту."""
    from aiogram import Bot
    from services import offer_document as offer_doc
    from database.requests.bot_rq import get_bot_by_offer_slug

    not_found = HTTPException(status_code=404, detail="Документ не найден")
    if not slug or len(slug) > 64:
        raise not_found
    bot = await get_bot_by_offer_slug(slug)
    if not bot or not bot.offer_file_id or not bot.bot_token_enc:
        raise not_found

    data = offer_doc.cache_get(slug)
    if data is None:
        try:
            telegram_bot = Bot(
                token=crypto.decrypt(bot.bot_token_enc), session=request.app.state.session
            )
            tg_file = await telegram_bot.get_file(bot.offer_file_id)
            buf = io.BytesIO()
            await telegram_bot.download_file(tg_file.file_path, destination=buf)
            data = buf.getvalue()
        except Exception as exc:
            logger.warning("Оферта бота %s: не удалось получить файл: %s", bot.id, exc)
            raise HTTPException(status_code=502, detail="Документ временно недоступен") from exc
        offer_doc.cache_put(slug, data)

    headers = {
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
        "X-Robots-Tag": "noindex",
        "X-Content-Type-Options": "nosniff",
    }
    file_kind = offer_doc.detect_offer_kind(bot.offer_file_name, bot.offer_file_mime)
    if not file_kind:
        if data.startswith(b"%PDF"):
            file_kind = "pdf"
        elif data.startswith(b"PK"):
            file_kind = "docx"
        else:
            file_kind = "doc"

    if file_kind == "pdf" or bot.offer_file_mime == offer_doc.PDF_MIME:
        headers["Content-Disposition"] = f'inline; filename="{bot.offer_file_name or "offer.pdf"}"'
        return Response(content=data, media_type="application/pdf", headers=headers)

    try:
        page = offer_doc.document_to_html_page(data, file_kind, bot.display_name)
    except Exception as exc:
        logger.warning(
            "Оферта бота %s: ошибка конвертации документа (%s): %s", bot.id, file_kind, exc
        )
        raise HTTPException(status_code=502, detail="Документ временно недоступен") from exc
    headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    return Response(content=page, media_type="text/html; charset=utf-8", headers=headers)


# ==========================================
# CHECKOUT API (ЮKassa 54-ФЗ и оплата тарифов)
# ==========================================
_checkout_media_cache: dict[str, bytes] = {}


async def _extract_tariff_photo_file_id(
    tariff: dict, funnel: object | None = None, bot_id: int | None = None
) -> tuple[str | None, str | None]:
    from database.requests.media_rq import find_thumbnail_file_id

    assets = tariff.get("media_assets") or tariff.get("mediaAssets") or []
    if isinstance(assets, list):
        for item in assets:
            if isinstance(item, dict):
                m_type = item.get("media_type") or item.get("mediaType") or "photo"
                fid = item.get("telegram_file_id") or item.get("file_id") or item.get("fileId")
                if fid and m_type == "photo":
                    return fid, item.get("mime_type") or "image/jpeg"
                elif fid and m_type == "video":
                    thumb_fid = item.get("thumbnailFileId") or item.get("thumbnail_file_id") or item.get("thumb_file_id")
                    if not thumb_fid and bot_id:
                        thumb_fid = await find_thumbnail_file_id(
                            bot_id,
                            asset_id=item.get("mediaAssetId") or item.get("media_asset_id"),
                            file_id=fid,
                        )
                    if thumb_fid:
                        return thumb_fid, "image/jpeg"
                    return fid, item.get("mime_type") or "video/mp4"
                elif fid and not m_type:
                    return fid, "image/jpeg"

    tariff_fid = tariff.get("media_file_id") or tariff.get("mediaFileId")
    tariff_type = tariff.get("media_type") or tariff.get("mediaType") or "photo"
    if tariff_fid:
        if tariff_type == "photo":
            return tariff_fid, "image/jpeg"
        elif tariff_type == "video":
            thumb_fid = tariff.get("thumbnailFileId") or tariff.get("thumbnail_file_id")
            if not thumb_fid and bot_id:
                thumb_fid = await find_thumbnail_file_id(bot_id, file_id=tariff_fid)
            if thumb_fid:
                return thumb_fid, "image/jpeg"
            return tariff_fid, "video/mp4"

    if funnel:
        from handlers.user_bot import _get_payment_node

        node_checkout = _get_payment_node(funnel)
        if node_checkout:
            checkout_assets = (
                getattr(node_checkout, "media_assets", None)
                or getattr(node_checkout, "mediaAssets", None)
                or []
            )
            if isinstance(checkout_assets, list):
                for item in checkout_assets:
                    if isinstance(item, dict):
                        m_type = item.get("media_type") or item.get("mediaType") or "photo"
                        fid = item.get("telegram_file_id") or item.get("file_id") or item.get("fileId")
                        if fid and m_type == "photo":
                            return fid, item.get("mime_type") or "image/jpeg"
                        elif fid and m_type == "video":
                            thumb_fid = item.get("thumbnailFileId") or item.get("thumbnail_file_id")
                            if not thumb_fid and bot_id:
                                thumb_fid = await find_thumbnail_file_id(
                                    bot_id,
                                    asset_id=item.get("mediaAssetId") or item.get("media_asset_id"),
                                    file_id=fid,
                                )
                            if thumb_fid:
                                return thumb_fid, "image/jpeg"
                            return fid, item.get("mime_type") or "video/mp4"
            n_fid = getattr(node_checkout, "media_file_id", None) or getattr(node_checkout, "mediaFileId", None)
            n_type = getattr(node_checkout, "media_type", None) or getattr(node_checkout, "mediaType", None) or "photo"
            if n_fid:
                if n_type == "photo":
                    return n_fid, "image/jpeg"
                elif n_type == "video":
                    thumb_fid = getattr(node_checkout, "thumbnail_file_id", None)
                    if not thumb_fid and bot_id:
                        thumb_fid = await find_thumbnail_file_id(bot_id, file_id=n_fid)
                    if thumb_fid:
                        return thumb_fid, "image/jpeg"
                    return n_fid, "video/mp4"

    return None, None


class CheckoutPayRequest(BaseModel):
    email: str


@api_router.get("/api/checkout/{payment_id}")
async def get_checkout_info(payment_id: str):
    from database.requests.client_payment_rq import get_client_payment
    from services.funnel_message import to_telegram_html
    from database.requests.user_rq import get_funnel_by_bot_id

    payment = await get_client_payment(payment_id)
    if not payment:
        raise HTTPException(status_code=404, detail="Платёж не найден")

    tariff = payment.tariff_snapshot or {}
    funnel = await get_funnel_by_bot_id(payment.bot.tg_bot_id) if payment.bot and payment.bot.tg_bot_id else None
    photo_fid, _ = await _extract_tariff_photo_file_id(
        tariff, funnel, bot_id=payment.bot.id if payment.bot else None
    )

    tariff_name = str(tariff.get("name") or "Доступ").strip()
    tariff_desc = str(tariff.get("description") or "").strip()
    old_p = 0.0
    try:
        raw_old = tariff.get("old_price") or tariff.get("oldPrice")
        if raw_old:
            old_p = float(raw_old)
    except (ValueError, TypeError):
        old_p = 0.0

    is_sub = bool(
        tariff.get("installments")
        or tariff.get("payment_type") == "recurring"
        or tariff.get("paymentType") == "recurring"
    )
    period = tariff.get("recurring_period") or tariff.get("recurringPeriod")

    offer_url = None
    if payment.bot:
        if payment.bot.offer_slug:
            offer_url = f"/legal/{payment.bot.offer_slug}"
        elif payment.bot.offer_url:
            offer_url = payment.bot.offer_url

    return {
        "payment_id": str(payment.id),
        "bot_name": payment.bot.display_name if payment.bot else "Магазин",
        "bot_username": payment.bot.username if payment.bot else None,
        "platform": getattr(payment.bot, "platform", "telegram"),
        "tariff_name": tariff_name,
        "tariff_description": tariff_desc,
        "tariff_description_html": to_telegram_html(tariff_desc) if tariff_desc else "",
        "price": float(payment.amount),
        "old_price": old_p,
        "is_subscription": is_sub,
        "recurring_period": period,
        "button_text": tariff.get("button_text") or ("Оформить подписку" if is_sub else "Оплатить"),
        "has_media": bool(photo_fid),
        "media_url": f"/api/checkout/{payment.id}/media" if photo_fid else None,
        "lead_email": getattr(payment.lead, "email", None),
        "payment_provider": getattr(payment.bot, "payment_provider", None) if payment.bot else None,
        "status": payment.status,
        "offer_url": offer_url,
    }


@api_router.get("/api/checkout/{payment_id}/media")
async def get_checkout_media(payment_id: str, request: Request):
    from database.requests.client_payment_rq import get_client_payment
    from database.requests.user_rq import get_funnel_by_bot_id
    from aiogram import Bot

    payment = await get_client_payment(payment_id)
    if not payment or not payment.bot or not payment.bot.bot_token_enc:
        raise HTTPException(status_code=404, detail="Медиа не найдено")

    tariff = payment.tariff_snapshot or {}
    funnel = await get_funnel_by_bot_id(payment.bot.tg_bot_id)
    photo_fid, mime = await _extract_tariff_photo_file_id(
        tariff, funnel, bot_id=payment.bot.id if payment.bot else None
    )
    if not photo_fid:
        raise HTTPException(status_code=404, detail="Изображение для тарифа не найдено")

    cached = _checkout_media_cache.get(photo_fid)
    if cached is None:
        try:
            telegram_bot = Bot(
                token=crypto.decrypt(payment.bot.bot_token_enc),
                session=request.app.state.session,
            )
            tg_file = await telegram_bot.get_file(photo_fid)
            buf = io.BytesIO()
            await telegram_bot.download_file(tg_file.file_path, destination=buf)
            raw_bytes = buf.getvalue()

            if mime and mime.startswith("video/"):
                import tempfile
                import cv2
                import os

                with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
                    tf.write(raw_bytes)
                    tmp_path = tf.name
                try:
                    cap = cv2.VideoCapture(tmp_path)
                    success, frame = cap.read()
                    cap.release()
                    if success and frame is not None:
                        _, encoded = cv2.imencode(".jpg", frame)
                        cached = encoded.tobytes()
                        mime = "image/jpeg"
                    else:
                        cached = raw_bytes
                except Exception as vid_exc:
                    logger.warning("Не удалось извлечь первый кадр из видео %s: %s", photo_fid, vid_exc)
                    cached = raw_bytes
                finally:
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass
            else:
                cached = raw_bytes

            if len(_checkout_media_cache) > 200:
                _checkout_media_cache.clear()
            _checkout_media_cache[photo_fid] = cached
        except Exception as exc:
            logger.warning("Не удалось загрузить фото тарифа %s: %s", photo_fid, exc)
            raise HTTPException(status_code=502, detail="Медиа временно недоступно") from exc

    return Response(
        content=cached,
        media_type=mime or "image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@api_router.post("/api/checkout/{payment_id}/pay")
async def submit_checkout_payment(payment_id: str, body: CheckoutPayRequest):
    import re
    from database.requests.client_payment_rq import get_client_payment
    from database.requests.user_rq import update_lead_email
    from database.requests.recurring_identity_rq import RecurringIdentityConflict, ensure_recurring_purchase_available
    from services.payment_link import generate_payment_link, RecurringPaymentDisabledError

    clean_email = (body.email or "").strip().lower()
    if not clean_email or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_email):
        raise HTTPException(status_code=422, detail="Укажите корректный email для отправки чека")

    payment = await get_client_payment(payment_id)
    if not payment:
        raise HTTPException(status_code=404, detail="Платёж не найден")

    # Keep the buyer email even when this is a retry of an already-created
    # provider payment. This also lets us recover a paid order before creating
    # another payment at YooKassa.
    if payment.lead_id:
        try:
            await update_lead_email(payment.lead_id, clean_email)
            logger.info("Email %s сохранён для лида %s бота %s", clean_email, payment.lead_id, payment.bot_id)
        except Exception as e:
            logger.warning("Не удалось сохранить email для лида: %s", e)

    if (
        getattr(payment, "provider", None) == "yookassa"
        and getattr(payment, "provider_payment_id", None)
    ):
        from services.payment_reconciliation import reconcile_yookassa_client_payment

        if await reconcile_yookassa_client_payment(payment.id):
            return {
                "status": "already_paid",
                "message": "Этот счёт уже успешно оплачен.",
                "return_url": bot_link(payment.bot),
            }

        from services.payment_providers.yookassa import YooKassaProvider

        provider_state = await YooKassaProvider().check_payment_status(
            payment.bot, payment.provider_payment_id
        )
        provider_confirmation = (
            (provider_state.raw_response or {}).get("confirmation")
            if isinstance(provider_state.raw_response, dict)
            else None
        )
        confirmation_url = (
            provider_confirmation.get("confirmation_url")
            if isinstance(provider_confirmation, dict)
            else None
        )
        if confirmation_url:
            try:
                await ensure_recurring_purchase_available(payment)
            except RecurringIdentityConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"confirmation_url": confirmation_url}
        raise HTTPException(
            status_code=409,
            detail=(
                "Платёж уже создан и проверяется ЮKassa. Не создавайте повторный счёт; "
                "обновите страницу через минуту или обратитесь к автору бота."
            ),
        )

    if payment.status == "succeeded":
        return {
            "status": "already_paid",
            "message": "Этот счёт уже успешно оплачен.",
            "return_url": bot_link(payment.bot),
        }

    tariff = payment.tariff_snapshot or {}
    tariff_name = str(tariff.get("name") or "Доступ").strip()
    tariff_desc = str(tariff.get("description") or "").strip()
    description = f"{tariff_name}: {tariff_desc}".strip(": ") or "Оплата доступа"
    lead_tg_id = payment.lead.telegram_id if payment.lead else 0

    try:
        payment_url = await generate_payment_link(
            bot_config=payment.bot,
            amount=float(payment.amount),
            description=description,
            lead_telegram_id=lead_tg_id,
            client_payment=payment,
            installments=tariff.get("installments", False),
            customer_email=clean_email,
        )
    except RecurringIdentityConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecurringPaymentDisabledError as exc:
        logger.warning(
            "Платёж %s отклонён: рекуррентные платежи не включены в магазине бота %s (%s)",
            payment.id,
            payment.bot_id,
            exc,
        )
        raise HTTPException(
            status_code=400,
            detail=(
                "Оплата по подписке временно недоступна для этого магазина. "
                "Владелец бота уже оповещён о необходимости включить регулярные списания в ЮKassa. "
                "Пожалуйста, свяжитесь с автором бота или попробуйте позже."
            ),
        )

    if not payment_url:
        if (
            getattr(payment, "provider", None) == "yookassa"
            and getattr(payment, "provider_payment_id", None)
        ):
            from services.payment_reconciliation import reconcile_yookassa_client_payment

            if await reconcile_yookassa_client_payment(payment.id):
                return {
                    "status": "already_paid",
                    "message": "Платёж уже прошёл. Доступ отправлен в Telegram.",
                    "return_url": bot_link(payment.bot),
                }
        logger.error("Не удалось сформировать ссылку ЮKassa для платежа %s с email %s", payment.id, clean_email)
        raise HTTPException(
            status_code=502,
            detail="Не удалось сформировать счёт в ЮKassa. Пожалуйста, проверьте настройки кассы бота или попробуйте позже.",
        )

    return {"confirmation_url": payment_url}


@api_router.delete("/api/bots/{bot_id}/leads")
async def reset_bot_leads(bot_id: int, request: Request):
    """Reset the CRM and bot statistics for its owner."""
    await get_owned_bot(bot_id, request)
    archived_count, archived_broadcasts = await reset_bot_crm(bot_id)
    return {
        "status": "ok",
        "deletedCount": archived_count,
        "archivedCount": archived_count,
        "archivedBroadcasts": archived_broadcasts,
        "revenue7d": [
            BotRevenueDayResponse(date=point.date, revenue_minor=point.revenue_minor).model_dump(by_alias=True)
            for point in empty_bot_card_revenue()
        ],
    }


@api_router.post("/api/bots/{bot_id}/invoices")
async def send_manual_invoice(
    bot_id: int, request: Request, body: ManualInvoiceRequest
):
    """Create a payment link from the saved funnel tariffs and send it to a lead."""
    bot = await get_owned_bot(bot_id, request)
    lead = await get_lead(bot_id, body.lead_telegram_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Клиент не найден")

    nodes = (bot.funnel_schema or {}).get("nodes", [])
    payment_node = next((node for node in nodes if node.get("id") == "payment"), None)
    available = (payment_node or {}).get("tariffs") or []

    target_ids = set(str(t_id) for t_id in body.tariff_ids)
    db_tariffs = await list_tariffs_by_bot_id(bot.id)
    tariffs = []

    for dt in db_tariffs:
        if str(dt.id) in target_ids:
            tariffs.append(
                {
                    "id": str(dt.id),
                    "name": dt.name,
                    "price": dt.price,
                    "payment_type": dt.payment_type,
                    "billing_period": dt.recurring_period,
                    "deliverables": dt.deliverables or [],
                }
            )
            target_ids.discard(str(dt.id))

    if target_ids:
        for tariff in available:
            if str(tariff.get("id")) in target_ids:
                tariffs.append(tariff)
                target_ids.discard(str(tariff.get("id")))

    if not tariffs:
        raise HTTPException(
            status_code=400, detail="Выберите действующий тариф"
        )

    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from database.requests.client_payment_rq import create_client_payment
    from services.funnel_message import to_telegram_html
    import uuid

    has_paid = any(float(t.get("price", 0) or 0) > 0 for t in tariffs)
    if has_paid and (not bot.payment_provider or not bot.payment_creds_enc):
        raise HTTPException(
            status_code=400, detail="Сначала подключите платёжную систему для платных тарифов"
        )
    if getattr(bot, "platform", None) == "max":
        from services.max_dialog import send_invoice
        try:
            await send_invoice(bot, lead.telegram_id, tariffs)
        except Exception as exc:
            raise HTTPException(502, "Не удалось отправить счёт в MAX.") from exc
        return {"status": "ok", "message": "Счёт отправлен"}
    batch_id = uuid.uuid4()
    payments = [
        await create_client_payment(
            bot_id=bot.id,
            lead_id=lead.id,
            provider="free" if float(tariff.get("price", 0) or 0) <= 0 else (bot.payment_provider or "free"),
            tariff=tariff,
            invoice_batch_id=batch_id,
        )
        for tariff in tariffs
    ]
    try:
        token = crypto.decrypt(bot.bot_token_enc)
        telegram_bot = Bot(
            token=token,
            session=request.app.state.session,
            default=DefaultBotProperties(parse_mode="HTML"),
        )
        if len(payments) == 1:
            p = payments[0]
            t_name = p.tariff_snapshot.get("name", "Тариф")
            t_desc = p.tariff_snapshot.get("description", "")
            amt = float(p.amount)
            if amt > 0:
                price_str = f"{amt:,.0f} ₽".replace(",", " ")
                btn_text = f"💳 Оплатить {price_str}"
            else:
                price_str = "Бесплатно"
                btn_text = "🎁 Получить доступ"
            msg = f"🧾 <b>Вам выставлен счёт: {escape(str(t_name))}</b>\n\nСумма: <b>{price_str}</b>"
            if t_desc:
                msg += f"\n\n{to_telegram_html(t_desc)}"
            msg += "\n\nНажмите кнопку ниже для перехода:"
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=btn_text,
                            callback_data=f"manual_invoice:{p.id}",
                        )
                    ]
                ]
            )
        else:
            msg = "🧾 <b>Вам выставлен счёт</b>\n\nВыберите подходящий тариф для оформления:"
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=f"{payment.tariff_snapshot.get('name', 'Тариф')} · {payment.amount:,.0f} ₽".replace(
                                ",", " "
                            ),
                            callback_data=f"manual_invoice:{payment.id}",
                        )
                    ]
                    for payment in payments
                ]
            )
        await telegram_bot.send_message(
            lead.telegram_id,
            msg,
            reply_markup=markup,
        )
    except Exception as exc:
        logger.exception("Не удалось отправить ручной счёт")
        raise HTTPException(
            status_code=502, detail="Не удалось отправить счёт в Telegram"
        ) from exc
    return {"status": "ok", "message": "Счёт отправлен"}


@api_router.get("/api/bots/{bot_id}/leads")
async def get_bot_leads_endpoint(
    bot_id: int, request: Request, search: str = None, page: int = 1, limit: int = 20
):
    await get_owned_bot(bot_id, request)
    leads, total = await get_leads_by_bot_id(
        bot_id, search=search, page=page, limit=limit
    )
    leads_resp = [
        LeadApiResponse.from_orm_lead(l).model_dump(by_alias=True) for l in leads
    ]
    return {"leads": leads_resp, "total": total}


@api_router.get("/api/bots/{bot_id}/stats")
async def get_bot_stats_endpoint(bot_id: int, request: Request):
    await get_owned_bot(bot_id, request)
    views, clicks, paid_users, sales, revenue = await get_bot_overview_stats(bot_id)
    conversion = round(paid_users / views * 100, 1) if views else 0.0

    return {
        "views": views,
        "clicks": clicks,
        "sales": sales,
        "paid_users": paid_users,
        "conversion": conversion,
        "revenue": revenue,
        "funnel_data": [
            {"name": "Запуск бота (/start)", "value": views},
            {"name": "Переход по воронке", "value": clicks},
            {"name": "Оплата тарифа", "value": paid_users},
        ],
        # Keep the response shape compatible without inventing a daily history.
        "chart_data": [],
        "events": [],
    }


@api_router.get("/api/bots/{bot_id}/stats/chart")
async def get_bot_chart_endpoint(
    bot_id: int,
    request: Request,
    period: str = "week",
):
    """Return daily sales + new-user counts for the chart widget."""
    await get_owned_bot(bot_id, request)
    if period not in ("week", "month"):
        period = "week"
    points = await get_chart_data(bot_id, period)
    return {"points": points}


# ── R7: аудитория и рассылки ─────────────────────────────────


@api_router.get(
    "/api/bots/{bot_id}/audience/summary", response_model=AudienceSummaryResponse
)
async def get_audience_summary_endpoint(bot_id: int, request: Request):
    """Честные счётчики активной аудитории бота по фильтрам рассылок."""
    await get_owned_bot(bot_id, request)
    return await get_audience_summary(bot_id)


@api_router.get("/api/bots/{bot_id}/audience", response_model=AudienceListResponse)
async def list_audience_endpoint(
    bot_id: int,
    request: Request,
    audience: str = "all",
    search: str = None,
    page: int = 1,
    limit: int = 20,
):
    """Страница аудитории с фильтром все/оплатившие/неоплатившие."""
    await get_owned_bot(bot_id, request)
    leads, total = await list_audience_leads(
        bot_id, audience=audience, page=page, limit=limit, search=search
    )

    lead_ids = [l.id for l in leads]
    payments_by_lead = {}
    if lead_ids:
        from database.models import ClientPayment, async_session
        from sqlalchemy import select

        async with async_session() as session:
            payments = await session.scalars(
                select(ClientPayment)
                .where(
                    ClientPayment.bot_id == bot_id,
                    ClientPayment.lead_id.in_(lead_ids),
                    ClientPayment.status == "succeeded",
                )
                .order_by(ClientPayment.created_at.desc())
            )
            for p in payments:
                payments_by_lead.setdefault(p.lead_id, []).append(p)

    return {
        "leads": [
            LeadApiResponse.from_orm_lead(
                l, payments=payments_by_lead.get(l.id, [])
            ).model_dump(by_alias=True)
            for l in leads
        ],
        "total": total,
    }


def _can_hide_subscription_purchase(payment, subscription, grants) -> bool:
    snapshot = payment.tariff_snapshot or {}
    if not any(snapshot.get(key) in ("recurring", "subscription") for key in ("payment_type", "paymentType")):
        return False
    if snapshot.get("is_recurring_renewal") is True or any(grant.status == "revoking" for grant in grants):
        return False
    if subscription and subscription.status in ("active", "past_due"):
        return False
    return payment.status == "refunded" or (
        payment.status == "succeeded"
        and (snapshot.get("auto_renew") is False or subscription is not None)
    )


@api_router.get("/api/bots/{bot_id}/leads/{lead_id}")
async def get_lead_detail_endpoint(bot_id: int, lead_id: int, request: Request):
    """Детальная карточка клиента: профиль, купленные тарифы, история оплат и права доступа."""
    bot = await get_owned_bot(bot_id, request)
    from database.models import ClientPayment, ChatAccessGrant, Lead, Subscription, async_session
    from sqlalchemy import select

    async with async_session() as session:
        lead = await session.scalar(
            select(Lead).where(Lead.id == lead_id, Lead.bot_id == bot.id)
        )
        if not lead:
            raise HTTPException(status_code=404, detail="Клиент не найден")

        payments = list(
            await session.scalars(
                select(ClientPayment)
                .where(
                    ClientPayment.lead_id == lead.id,
                    ClientPayment.bot_id == bot.id,
                )
                .order_by(ClientPayment.created_at.desc())
            )
        )
        payment_ids = [p.id for p in payments]
        grants = []
        if payment_ids:
            grants = list(
                await session.scalars(
                    select(ChatAccessGrant).where(
                        ChatAccessGrant.client_payment_id.in_(payment_ids)
                    )
                )
            )
        grants_by_payment = {}
        for g in grants:
            grants_by_payment.setdefault(g.client_payment_id, []).append(g)

        subscriptions = list(
            await session.scalars(
                select(Subscription)
                .where(Subscription.bot_id == bot.id, Subscription.lead_id == lead.id)
                .order_by(Subscription.created_at.desc())
            )
        )
        subscriptions_by_tariff = {}
        subscriptions_by_payment = {}
        for subscription in subscriptions:
            subscriptions_by_tariff.setdefault(str(subscription.tariff_id), subscription)
            subscriptions_by_payment.setdefault(subscription.initial_payment_id, subscription)

        total_paid = sum(
            float(p.amount) for p in payments if p.status == "succeeded"
        )
        payments_data = []
        for p in payments:
            snap = dict(p.tariff_snapshot or {})
            # Keep each subscription visible once in "Купленные тарифы";
            # individual recurring charges remain in the payment ledger and totals.
            if snap.get("is_recurring_renewal") is True:
                continue
            p_grants = grants_by_payment.get(p.id, [])
            payment_type = snap.get("payment_type") or snap.get("paymentType") or "one_time"
            subscription = subscriptions_by_tariff.get(str(p.tariff_id))
            terminated = bool(snap.get("subscription_terminated_at"))
            auto_renew = False
            subscription_status = "terminated" if terminated else None
            current_subscription = subscription and subscription.initial_payment_id == p.id
            if payment_type in ("recurring", "subscription") and current_subscription and not terminated:
                subscription_status = subscription.status
                auto_renew = (
                    subscription.status in ("active", "past_due")
                    and (subscription.tariff_snapshot or {}).get("auto_renew", True) is not False
                    and bool(subscription.provider_payment_method_id)
                )
            payments_data.append(
                {
                    "id": str(p.id),
                    "tariffId": str(p.tariff_id),
                    "name": snap.get("name") or "Тариф",
                    "amount": float(p.amount),
                    "currency": p.currency,
                    "provider": p.provider,
                    "status": p.status,
                    "paidAt": p.paid_at.isoformat() if p.paid_at else None,
                    "createdAt": p.created_at.isoformat() if p.created_at else None,
                    "paymentType": payment_type,
                    "billingPeriod": snap.get("billing_period")
                    or snap.get("billingPeriod"),
                    "autoRenew": auto_renew,
                    "subscriptionStatus": subscription_status,
                    "hiddenFromPurchaseHistory": bool(snap.get("hidden_from_purchase_history_at")),
                    "canHidePurchase": _can_hide_subscription_purchase(
                        p, subscriptions_by_payment.get(p.id), p_grants,
                    ),
                    "canResumeAutoRenew": bool(
                        not terminated and p.status == "succeeded" and (
                            (current_subscription and subscription.provider_payment_method_id and subscription.status != "terminated")
                            or ((not subscription or current_subscription) and p.provider == "yookassa" and p.provider_payment_id)
                        )
                    ),
                    "deliverables": snap.get("deliverables") or [],
                    "grants": [
                        {
                            "id": str(g.id),
                            "chatId": g.chat_id,
                            "status": g.status,
                            "inviteLink": g.invite_link,
                            "expiresAt": g.expires_at.isoformat()
                            if g.expires_at
                            else None,
                        }
                        for g in p_grants
                    ],
                }
            )

        return {
            "lead": {
                "id": lead.id,
                "botId": lead.bot_id,
                "telegramId": lead.telegram_id,
                "username": lead.username,
                "firstName": lead.first_name,
                "currentStep": lead.current_step_id,
                "hasPurchased": lead.has_purchased or len(payments_data) > 0,
                "createdAt": lead.created_at.isoformat() if lead.created_at else None,
                "totalPaid": round(total_paid, 2),
            },
            "payments": payments_data,
        }


@api_router.post("/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/refund")
async def refund_client_payment_endpoint(
    bot_id: int, lead_id: int, payment_id: UUID, request: Request
):
    """Create a real YooKassa refund, then revoke paid access locally."""
    bot = await get_owned_bot(bot_id, request)
    from database.models import ClientPayment, ChatAccessGrant, Lead, Subscription, Tariff, async_session
    from sqlalchemy import func, select
    from sqlalchemy.orm.attributes import flag_modified
    from decimal import Decimal

    grants_to_kick = []
    lead_telegram_id = None
    bot_token_enc = bot.bot_token_enc

    async with async_session() as session:
        payment = await session.scalar(
            select(ClientPayment)
            .where(
                ClientPayment.id == payment_id,
                ClientPayment.lead_id == lead_id,
                ClientPayment.bot_id == bot.id,
            )
            .with_for_update()
        )
        if not payment:
            raise HTTPException(status_code=404, detail="Платёж не найден")
        if payment.status != "succeeded":
            raise HTTPException(
                status_code=400,
                detail="Возврат можно оформить только для успешно оплаченного платежа",
            )
        if payment.provider != "yookassa":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Автоматический возврат через {payment.provider} пока не подключён. "
                    "Для этого платежа оформите возврат в кабинете кассы."
                ),
            )
        if not payment.provider_payment_id:
            raise HTTPException(
                status_code=409,
                detail="У платежа нет идентификатора ЮKassa — автоматический возврат невозможен.",
            )

        from services.payment_providers.yookassa import YooKassaProvider

        refund = await YooKassaProvider().refund_payment(
            bot_config=bot,
            payment=payment,
            idempotency_key=f"refund-{payment.id}",
        )
        if not refund.success:
            raise HTTPException(
                status_code=409,
                detail=(
                    refund.error_message
                    or "ЮKassa не подтвердила возврат. Доступ и подписка клиента не изменены."
                ),
            )

        payment.status = "refunded"
        snapshot = dict(payment.tariff_snapshot or {})
        snapshot["refunded_at"] = datetime.now(timezone.utc).isoformat()
        snapshot["provider_refund_id"] = refund.provider_refund_id
        payment.tariff_snapshot = snapshot
        flag_modified(payment, "tariff_snapshot")

        subscriptions = list(
            await session.scalars(
                select(Subscription)
                .where(
                    Subscription.bot_id == bot.id,
                    Subscription.lead_id == lead_id,
                    Subscription.tariff_id == payment.tariff_id,
                    Subscription.status.in_(("active", "past_due")),
                )
                .with_for_update(of=Subscription)
            )
        )
        for subscription in subscriptions:
            subscription_snapshot = dict(subscription.tariff_snapshot or {})
            subscription_snapshot["auto_renew"] = False
            subscription_snapshot["auto_renew_cancelled_at"] = datetime.now(timezone.utc).isoformat()
            subscription.tariff_snapshot = subscription_snapshot
            subscription.status = "canceled"
            subscription.canceled_at = datetime.now(timezone.utc)
            subscription.last_error = "Отменено после возврата через ЮKassa"
            flag_modified(subscription, "tariff_snapshot")

        grants_to_kick = list(
            await session.scalars(
                select(ChatAccessGrant)
                .where(ChatAccessGrant.client_payment_id == payment.id, ChatAccessGrant.status != "revoked")
                .with_for_update(of=ChatAccessGrant)
            )
        )
        for grant in grants_to_kick:
            grant.status = "revoking"

        lead = await session.scalar(
            select(Lead)
            .where(Lead.id == lead_id, Lead.bot_id == bot.id)
            .with_for_update(of=Lead)
        )
        if lead:
            lead_telegram_id = lead.telegram_id

        if payment.tariff_id and lead and not lead.is_archived:
            try:
                tariff = await session.get(Tariff, UUID(str(payment.tariff_id)))
                if tariff:
                    tariff.total_buyers = max(0, tariff.total_buyers - 1)
                    tariff.total_revenue = max(
                        Decimal("0.00"),
                        (tariff.total_revenue or Decimal("0.00")) - payment.amount,
                    )
            except ValueError:
                logger.warning("Некорректный tariff_id при возврате платежа %s", payment.id)

        other_paid = await session.scalar(
            select(func.count(ClientPayment.id)).where(
                ClientPayment.lead_id == lead_id,
                ClientPayment.bot_id == bot.id,
                ClientPayment.id != payment.id,
                ClientPayment.status == "succeeded",
            )
        )
        if lead and not other_paid:
            lead.has_purchased = False
        await session.commit()

    kicked = pending = 0
    if getattr(bot, "platform", None) == "max":
        from services.max_access import revoke_max_grants
        kicked, pending = await revoke_max_grants(grants_to_kick)
    else:
        from services.chat_access import revoke_telegram_chat_grants
        kicked, pending = await revoke_telegram_chat_grants(
            bot_token_enc, grants_to_kick, getattr(request.app.state, "session", None),
        )

    return {
        "status": "partial" if pending else "ok",
        "message": "Возврат подтверждён. Повторяем отзыв доступа в мессенджере." if pending else "ЮKassa подтвердила возврат. Подписка и доступ отменены.",
        "providerRefundId": refund.provider_refund_id,
        "removedFromChats": kicked,
    }


@api_router.post("/api/bots/{bot_id}/leads/{lead_id}/access/revoke")
async def revoke_lead_access_endpoint(bot_id: int, lead_id: int, request: Request):
    """Revoke all chat access issued to an owned bot's lead without changing payments."""
    bot = await get_owned_bot(bot_id, request)
    from database.models import ClientPayment, ChatAccessGrant, Lead, async_session
    from sqlalchemy import select

    async with async_session() as session:
        lead = await session.scalar(
            select(Lead).where(Lead.id == lead_id, Lead.bot_id == bot.id)
        )
        if not lead:
            raise HTTPException(status_code=404, detail="Клиент не найден")

        payment_ids = list(
            await session.scalars(
                select(ClientPayment.id).where(
                    ClientPayment.bot_id == bot.id,
                    ClientPayment.lead_id == lead.id,
                )
            )
        )
        grants = []
        if payment_ids:
            grants = list(
                await session.scalars(
                    select(ChatAccessGrant)
                    .where(
                        ChatAccessGrant.client_payment_id.in_(payment_ids),
                        ChatAccessGrant.status != "revoked",
                    )
                    .with_for_update()
                )
            )
        for grant in grants:
            grant.status = "revoking"
        await session.commit()

    kicked = pending = 0
    if getattr(bot, "platform", None) == "max":
        from services.max_access import revoke_max_grants
        kicked, pending = await revoke_max_grants(grants)
    else:
        from services.chat_access import revoke_telegram_chat_grants
        kicked, pending = await revoke_telegram_chat_grants(
            bot.bot_token_enc, grants, getattr(request.app.state, "session", None),
        )

    return {
        "status": "partial" if pending else "ok",
        "message": "Повторяем отзыв доступа в мессенджере." if pending else "Доступ клиента отозван",
        "revokedGrants": len(grants),
        "removedFromChats": kicked,
    }


@api_router.post(
    "/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/cancel-subscription"
)
async def cancel_lead_subscription_endpoint(
    bot_id: int, lead_id: int, payment_id: UUID, request: Request
):
    """Отмена автопродления подписки у клиента."""
    bot = await get_owned_bot(bot_id, request)
    from database.requests.client_payment_rq import cancel_client_payment_subscription
    from database.requests.recurring_identity_rq import RecurringIdentityConflict

    try:
        payment = await cancel_client_payment_subscription(payment_id, lead_id, bot.id)
    except RecurringIdentityConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not payment:
        raise HTTPException(status_code=404, detail="Платёж не найден")

    snapshot = payment.tariff_snapshot or {}
    if (
        snapshot.get("payment_type") not in ("recurring", "subscription")
        and snapshot.get("paymentType") not in ("recurring", "subscription")
    ):
        raise HTTPException(status_code=400, detail="Этот платёж не является подпиской")

    return {"status": "ok", "message": "Автосписание успешно отменено"}


@api_router.post("/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/hide-subscription-purchase")
async def hide_lead_subscription_purchase(bot_id: int, lead_id: int, payment_id: UUID, request: Request):
    bot = await get_owned_bot(bot_id, request)
    from database.models import ChatAccessGrant, ClientPayment, Subscription, async_session
    from sqlalchemy import select

    async with async_session() as session:
        payment = await session.scalar(select(ClientPayment).where(
            ClientPayment.id == payment_id, ClientPayment.bot_id == bot.id, ClientPayment.lead_id == lead_id,
        ).with_for_update(of=ClientPayment))
        if not payment:
            raise HTTPException(status_code=404, detail="Покупка не найдена")
        subscription = await session.scalar(select(Subscription).where(
            Subscription.initial_payment_id == payment.id,
            Subscription.bot_id == bot.id, Subscription.lead_id == lead_id,
        ).order_by(Subscription.created_at.desc()).limit(1).with_for_update(of=Subscription))
        grants = list(await session.scalars(select(ChatAccessGrant).where(
            ChatAccessGrant.client_payment_id == payment.id,
        )))
        if not _can_hide_subscription_purchase(payment, subscription, grants):
            raise HTTPException(status_code=409, detail="Можно скрыть только прошлую подписку с завершённым управлением доступом.")
        snapshot = dict(payment.tariff_snapshot or {})
        snapshot.setdefault("hidden_from_purchase_history_at", datetime.now(timezone.utc).isoformat())
        payment.tariff_snapshot = snapshot
        await session.commit()
    return {"status": "ok", "message": "Старая подписка скрыта из карточки клиента"}


@api_router.post("/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/resume-subscription")
async def resume_lead_subscription_endpoint(bot_id: int, lead_id: int, payment_id: UUID, request: Request):
    bot = await get_owned_bot(bot_id, request)
    from database.requests.client_payment_rq import (
        SubscriptionPaymentMethodRequired, get_client_payment, resume_client_payment_subscription,
    )
    from services.payment_webhook import (
        PaymentProviderUnavailable, PaymentWebhookError, verify_payment_notification,
    )

    try:
        try:
            payment = await resume_client_payment_subscription(payment_id, lead_id, bot.id)
        except SubscriptionPaymentMethodRequired:
            order = await get_client_payment(payment_id)
            if not order or order.provider != "yookassa" or not order.provider_payment_id:
                raise
            try:
                verified = await verify_payment_notification("yookassa", bot, {
                    "event": "payment.succeeded", "object": {"id": order.provider_payment_id},
                }, {})
            except PaymentProviderUnavailable as exc:
                raise HTTPException(status_code=503, detail="ЮKassa временно недоступна.") from exc
            except PaymentWebhookError as exc:
                raise ValueError("ЮKassa не подтвердила исходную оплату подписки.") from exc
            if not (
                verified.client_payment_id == order.id and verified.payment_id == order.provider_payment_id
                and verified.amount == order.amount and verified.currency == order.currency
                and verified.payment_method_saved and verified.payment_method_id
            ):
                raise
            payment = await resume_client_payment_subscription(
                payment_id, lead_id, bot.id, verified_method_id=verified.payment_method_id,
            )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not payment:
        raise HTTPException(status_code=404, detail="Платёж не найден")
    return {"status": "ok", "message": "Автопродление возобновлено"}


@api_router.post("/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/terminate-subscription")
async def terminate_lead_subscription_endpoint(bot_id: int, lead_id: int, payment_id: UUID, request: Request):
    bot = await get_owned_bot(bot_id, request)
    from database.models import ChatAccessGrant, ClientPayment, Lead, Subscription, async_session
    from sqlalchemy import or_, select

    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(select(ClientPayment).where(
            ClientPayment.id == payment_id, ClientPayment.lead_id == lead_id, ClientPayment.bot_id == bot.id,
        ))
        if not payment:
            raise HTTPException(status_code=404, detail="Платёж не найден")
        lead = await session.get(Lead, lead_id)
        purchase_scope = (
            ClientPayment.bot_id == bot.id,
            ClientPayment.lead_id == lead_id,
            ClientPayment.tariff_id == payment.tariff_id,
            ClientPayment.status == "succeeded",
            or_(
                ClientPayment.tariff_snapshot["payment_type"].astext.in_(("recurring", "subscription")),
                ClientPayment.tariff_snapshot["paymentType"].astext.in_(("recurring", "subscription")),
            ),
        )
        purchases = list(await session.scalars(
            select(ClientPayment).where(*purchase_scope).order_by(ClientPayment.id).with_for_update()
        ))
        if payment_id not in {purchase.id for purchase in purchases}:
            raise HTTPException(status_code=409, detail="Прекратить можно только оплаченную подписку")
        if any(
            purchase.fulfillment_status == "processing"
            and purchase.fulfillment_next_retry_at
            and purchase.fulfillment_next_retry_at > now
            for purchase in purchases
        ):
            raise HTTPException(status_code=409, detail="Бот выдаёт доступ по оплате. Повторите после завершения выдачи.")
        subscriptions = list(await session.scalars(select(Subscription).where(
            Subscription.bot_id == bot.id, Subscription.lead_id == lead_id,
            Subscription.tariff_id == payment.tariff_id,
        ).with_for_update()))
        if (payment.tariff_snapshot or {}).get("subscription_terminated_at") and any(
            sub.status != "terminated" and sub.initial_payment_id != payment_id for sub in subscriptions
        ):
            raise HTTPException(status_code=409, detail="У клиента есть новая подписка. Откройте её карточку.")

        for purchase in purchases:
            snapshot = dict(purchase.tariff_snapshot or {})
            snapshot.setdefault("subscription_terminated_at", now.isoformat())
            snapshot["auto_renew"] = False
            purchase.tariff_snapshot = snapshot
        for sub in subscriptions:
            sub.status = "terminated"
            sub.canceled_at = sub.canceled_at or now
            sub.next_charge_at = None
            sub.tariff_snapshot = {**(sub.tariff_snapshot or {}), "auto_renew": False}

        purchase_ids = [purchase.id for purchase in purchases]
        grants = list(await session.scalars(select(ChatAccessGrant).where(
            ChatAccessGrant.client_payment_id.in_(purchase_ids),
            ChatAccessGrant.status.in_(("active", "issued", "revoking")),
        ).with_for_update()))
        for grant in grants:
            grant.status = "revoking"
        chat_ids = {grant.chat_id for grant in grants}
        protected_chats = set(await session.scalars(select(ChatAccessGrant.chat_id).where(
            ChatAccessGrant.bot_id == bot.id, ChatAccessGrant.lead_id == lead_id,
            ChatAccessGrant.chat_id.in_(chat_ids),
            ChatAccessGrant.client_payment_id.notin_(purchase_ids),
            ChatAccessGrant.status.in_(("active", "issued")),
            or_(ChatAccessGrant.expires_at.is_(None), ChatAccessGrant.expires_at > now),
        ))) if chat_ids else set()
        telegram_id = lead.telegram_id if lead else None
        await session.commit()

    from services.subscription_access import revoke_subscription_chat_access

    if getattr(bot, "platform", None) == "max":
        from services.max_access import revoke_max_grants
        removed, pending = await revoke_max_grants(grants)
    else:
        removed, pending = await revoke_subscription_chat_access(
            bot.bot_token_enc, telegram_id, grants, protected_chats,
            getattr(request.app.state, "session", None),
        )
    return {
        "status": "partial" if pending else "ok",
        "message": (
            "Подписка прекращена. Мессенджер не подтвердил отзыв части доступов. Проверьте права бота и повторите отзыв."
            if pending else "Подписка прекращена, доступ отозван. Оплата сохранена."
        ),
        "removedFromChats": removed,
    }


@api_router.post("/api/bots/{bot_id}/broadcasts", response_model=BroadcastApiResponse)
async def create_broadcast_endpoint(
    bot_id: int, request: Request, body: BroadcastCreateRequest
):
    """Создаёт рассылку со снимком получателей; дата в будущем — scheduled."""
    bot = await get_owned_bot(bot_id, request)
    try:
        broadcast = await create_broadcast(
            bot.id,
            body.text,
            body.audience,
            scheduled_at=body.scheduled_at,
            media_asset_ids=body.media_asset_ids,
            button=body.button,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    owner_tg_id = getattr(getattr(bot, "owner", None), "telegram_id", None)
    if owner_tg_id:
        event_bus.publish_user(
            owner_tg_id,
            "broadcast:status_changed",
            {
                "botId": bot.id,
                "broadcastId": str(broadcast.id),
                "status": broadcast.status,
            },
        )
    else:
        await event_bus.publish_bot(
            bot.id,
            "broadcast:status_changed",
            {
                "botId": bot.id,
                "broadcastId": str(broadcast.id),
                "status": broadcast.status,
            },
        )
    return BroadcastApiResponse.from_orm_broadcast(broadcast).model_dump(by_alias=True)


@api_router.get("/api/bots/{bot_id}/broadcasts", response_model=BroadcastListResponse)
async def list_broadcasts_endpoint(bot_id: int, request: Request):
    await get_owned_bot(bot_id, request)
    broadcasts = await list_broadcasts(bot_id)
    return {
        "broadcasts": [
            BroadcastApiResponse.from_orm_broadcast(b).model_dump(by_alias=True)
            for b in broadcasts
        ]
    }


async def _get_owned_broadcast(broadcast_id: UUID, request: Request):
    """Загружает рассылку только когда её бот принадлежит пользователю."""
    broadcast = await get_broadcast(broadcast_id)
    if broadcast is None or broadcast.status == "archived":
        raise HTTPException(status_code=404, detail="Рассылка не найдена")
    await get_owned_bot(broadcast.bot_id, request)
    return broadcast


@api_router.get("/api/broadcasts/{broadcast_id}", response_model=BroadcastApiResponse)
async def get_broadcast_endpoint(broadcast_id: UUID, request: Request):
    broadcast = await _get_owned_broadcast(broadcast_id, request)
    return BroadcastApiResponse.from_orm_broadcast(broadcast).model_dump(by_alias=True)


@api_router.post(
    "/api/broadcasts/{broadcast_id}/retry", response_model=BroadcastApiResponse
)
async def retry_broadcast_endpoint(broadcast_id: UUID, request: Request):
    """Повторяет только неудачные доставки; успешные не дублируются."""
    try:
        broadcast = await _get_owned_broadcast(broadcast_id, request)
        requeued = await requeue_failed_recipients(broadcast.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if requeued == 0:
        raise HTTPException(
            status_code=400, detail="Нет неудачных доставок для повтора"
        )
    await event_bus.publish_bot(
        broadcast.bot_id,
        "broadcast:status_changed",
        {
            "botId": broadcast.bot_id,
            "broadcastId": str(broadcast.id),
            "status": "queued",
        },
    )
    return BroadcastApiResponse.from_orm_broadcast(broadcast).model_dump(by_alias=True)


@api_router.post(
    "/api/broadcasts/{broadcast_id}/cancel", response_model=BroadcastApiResponse
)
async def cancel_broadcast_endpoint(broadcast_id: UUID, request: Request):
    """Отменяет рассылку, которая ещё не начала отправляться."""
    broadcast = await _get_owned_broadcast(broadcast_id, request)
    try:
        await cancel_broadcast(broadcast.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    updated = await get_broadcast(broadcast.id)
    if updated:
        await event_bus.publish_bot(
            broadcast.bot_id,
            "broadcast:status_changed",
            {
                "botId": broadcast.bot_id,
                "broadcastId": str(updated.id),
                "status": updated.status,
            },
        )
    return BroadcastApiResponse.from_orm_broadcast(updated).model_dump(by_alias=True)


@api_router.api_route("/api/events", methods=["GET", "POST"])
async def sse_events_endpoint(request: Request):
    """Server-Sent Events stream for real-time notifications (upload completion, media sync, broadcasts)."""
    current_user = await get_current_user(request)
    user_tg_id = current_user.telegram_id

    async def event_generator():
        queue = await event_bus.subscribe(user_tg_id)
        try:
            yield "event: connected\ndata: {}\n\n"
            while True:
                try:
                    if await request.is_disconnected():
                        break
                except Exception:
                    pass
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    event_type = event.get("type", "message")
                    payload = json.dumps(event.get("data", {}), ensure_ascii=False)
                    yield f"event: {event_type}\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            pass
        except Exception as exc:
            logger.debug("SSE client disconnected (%s): %s", user_tg_id, exc)
        finally:
            await event_bus.unsubscribe(user_tg_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
