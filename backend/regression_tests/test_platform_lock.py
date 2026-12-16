"""Offline contracts for choosing a messenger once, before a credential exists."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import JSON, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import api_router as api
import max_router
from database.models import BotConfig, MaxBotConnection, User
from database.requests import bot_rq, max_bot_rq
from services.bot_pricing import BotPricingService, UnsupportedPlatformError
from services.security import crypto

pytestmark = pytest.mark.anyio


@pytest.fixture
async def dashboard(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(bot_rq, "async_session", sessions)
    monkeypatch.setattr(max_bot_rq, "async_session", sessions)
    # Only the bot tables and count projection are needed for these API operations.
    monkeypatch.setattr(BotConfig.__table__.c.funnel_schema, "type", JSON())
    async with engine.begin() as conn:
        await conn.run_sync(BotConfig.__table__.create)
        await conn.run_sync(MaxBotConnection.__table__.create)
        await conn.execute(text("CREATE TABLE leads (id INTEGER, bot_id INTEGER, is_archived BOOLEAN)"))

    owner = SimpleNamespace(id=12, telegram_id=101, lifetime_slots=1)
    monkeypatch.setattr(api, "ADMIN_TELEGRAM_IDS", frozenset())
    monkeypatch.setattr(api, "get_current_user", AsyncMock(return_value=owner))
    monkeypatch.setattr(api, "create_user_if_not_exists", AsyncMock(return_value=owner))
    monkeypatch.setattr(api, "get_user_bots", AsyncMock(return_value=[]))
    monkeypatch.setattr(api, "apply_available_free_slot_to_bot", AsyncMock())
    monkeypatch.setattr(api, "get_bot_subscription", AsyncMock(return_value=None))
    monkeypatch.setattr(api, "TG_WEBHOOK_URL", "https://telegram.example")
    monkeypatch.setattr(api, "WEBHOOK_URL", "https://max.example")

    async def get_bot(bot_id):
        async with sessions() as session:
            bot = await session.get(BotConfig, bot_id)
            if bot:
                bot.owner = User(id=owner.id, telegram_id=owner.telegram_id)
            return bot

    monkeypatch.setattr(api, "get_bot_by_id", get_bot)
    app = FastAPI()
    app.include_router(api.api_router)
    app.include_router(max_router.max_router)
    app.state.session = None
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client
    finally:
        await engine.dispose()


@pytest.mark.parametrize("requested,expected", [(None, "telegram"), ("max", "max"), ("telegram", "telegram")])
async def test_create_persists_platform_and_keeps_owner_and_slot_rules(dashboard, requested, expected):
    payload = {"displayName": "Shop", "ownerUserId": 999}
    if requested:
        payload["platform"] = requested
    response = await dashboard.post("/api/bots", json=payload)
    assert response.status_code == 200
    assert response.json()["platform"] == expected
    assert response.json()["status"] == "draft"
    assert not response.json()["mediaSyncDone"]
    bot_id = response.json()["id"]
    api.apply_available_free_slot_to_bot.assert_awaited_once_with(101, bot_id)
    assert (await api.get_bot_by_id(bot_id)).owner_id == 12
    path = f"/api/bots/{bot_id}"
    assert (await dashboard.get(path)).json()["platform"] == expected
    quote = (await dashboard.get(path + "/quote")).json()
    assert quote["platforms"] == [expected] and quote["totalMinor"] == 99000
    api.get_user_bots.return_value = [SimpleNamespace(has_lifetime_license=True)]
    assert (await dashboard.post("/api/bots", json=payload)).status_code == 200
    api.apply_available_free_slot_to_bot.assert_awaited_once()


async def test_unknown_platform_and_cross_token_rejected_before_provider_calls(dashboard, monkeypatch):
    import aiogram
    telegram = Mock()
    max_api = Mock()
    monkeypatch.setattr(aiogram, "Bot", telegram)
    monkeypatch.setattr(max_router, "MaxAPI", max_api)
    for platform in ["vk", "", None, ["max", "telegram"]]:
        assert (await dashboard.post("/api/bots", json={"platform": platform})).status_code == 422
    assert (await dashboard.post("/api/bots", json={"platform": "max", "token": "tg"})).status_code == 409
    for platform, other in [("telegram", "max"), ("max", "telegram")]:
        bot_id = (await dashboard.post("/api/bots", json={"platform": platform})).json()["id"]
        path = f"/api/bots/{bot_id}"
        for method in (dashboard.put, dashboard.patch):
            response = await method(path, json={"platform": other, "displayName": "Changed"})
            assert response.status_code == 409
        if platform == "max":
            response = await dashboard.patch(path, json={"token": "tg"})
        else:
            response = await dashboard.post(path + "/max", json={"token": "max"})
        assert response.status_code == 409
        with pytest.raises(bot_rq.BotPlatformConflict):
            await bot_rq.update_bot_config(bot_id, platform=other)
        if platform == "max":
            with pytest.raises(bot_rq.BotPlatformConflict):
                await bot_rq.update_bot_config(bot_id, tg_bot_id=123)
        bot = await api.get_bot_by_id(bot_id)
        assert bot.platform == platform and bot.display_name != "Changed"
        assert not bot.bot_token_enc and not bot.tg_bot_id
    telegram.assert_not_called()
    max_api.assert_not_called()


async def test_unconnected_max_draft_cannot_publish_or_pay(dashboard, monkeypatch):
    bot_id = (await dashboard.post("/api/bots", json={"platform": "max"})).json()["id"]
    path = f"/api/bots/{bot_id}"
    monkeypatch.setattr(api, "list_connected_chats", AsyncMock(return_value=[]))
    monkeypatch.setattr(api, "_tariffs_for_bot", AsyncMock(return_value=[]))
    monkeypatch.setattr(api, "evaluate_funnel_readiness", Mock(return_value=SimpleNamespace(is_ready=True, reasons=[])))
    bot = await api.get_bot_by_id(bot_id)
    ready = await dashboard.get(path + "/readiness")
    assert not ready.json()["isReady"] and "MAX" in ready.json()["summary"]
    with pytest.raises(HTTPException) as exc:
        await api._check_purchase(bot, bot.owner)
    assert exc.value.status_code == 409
    assert (await dashboard.post(path + "/toggle", json={"action": "start"})).status_code == 409
    assert (await dashboard.post(path + "/media-sync")).status_code == 409
    assert not (await api.get_bot_by_id(bot_id)).media_sync_done
    await max_bot_rq.save_max_bot_connection(
        bot_id=bot_id, owner_id=12, max_bot_id=42, token="offline", webhook_secret="offline"
    )
    assert (await dashboard.get(path + "/readiness")).json()["isReady"]
    await api._check_purchase(await api.get_bot_by_id(bot_id), bot.owner)


async def test_cross_platform_webhooks_do_not_route(monkeypatch):
    import main
    bot = SimpleNamespace(platform="max", status="active")
    monkeypatch.setattr(main, "get_bot_by_id", AsyncMock(return_value=bot))
    monkeypatch.setattr(main, "SECRET_KEY", "offline")
    request = SimpleNamespace(headers={"X-Telegram-Bot-Api-Secret-Token": "offline"}, json=AsyncMock())
    with pytest.raises(HTTPException) as exc:
        await main.client_bots_webhook(3, request)
    assert exc.value.status_code == 404
    request.json.assert_not_awaited()
    bot.platform = "telegram"
    monkeypatch.setattr(max_router, "get_bot_by_id", AsyncMock(return_value=bot))
    connection = SimpleNamespace(webhook_secret_enc=crypto.encrypt("offline"))
    monkeypatch.setattr(max_router, "get_max_bot_connection", AsyncMock(return_value=connection))
    monkeypatch.setattr(max_router, "register_max_chat", AsyncMock())
    request.headers = {"X-Max-Bot-Api-Secret": "offline"}
    request.json.return_value = {"update_type": "bot_added", "chat_id": 21}
    await max_router.max_webhook(3, request)
    max_router.register_max_chat.assert_not_awaited()


async def test_quote_rejects_mixed_and_unknown_platforms():
    for platforms in [{"max", "telegram"}, {"vk"}, set()]:
        with pytest.raises(UnsupportedPlatformError):
            BotPricingService().quote("sales_funnel", platforms)


@pytest.mark.parametrize("platform,other", [("telegram", "max"), ("max", "telegram")])
async def test_billing_uses_persisted_messenger_before_receipts_or_charges(
    dashboard, monkeypatch, platform, other
):
    bot_id = (await dashboard.post("/api/bots", json={"platform": platform})).json()["id"]
    owner = api.get_current_user.return_value
    owner.email = "buyer@example.org"
    owner.subscription_payment_method_enc = b"offline"
    monkeypatch.setattr(api, "BILLING_ENABLED", True)
    monkeypatch.setattr(api, "_receipt_owner", AsyncMock(return_value=owner))
    monkeypatch.setattr(api, "_check_purchase", AsyncMock())
    monkeypatch.setattr(api, "cards", lambda user: ["offline"])
    monkeypatch.setattr(api, "card_id", lambda card: "offline")
    monkeypatch.setattr(api, "create_checkout", AsyncMock(return_value={
        "paymentId": "offline", "confirmationUrl": "https://checkout.example"
    }))
    monkeypatch.setattr(api, "create_recurring_payment", AsyncMock(return_value=(False, None)))
    quote = Mock(wraps=api.bot_pricing_service.quote)
    monkeypatch.setattr(api.bot_pricing_service, "quote", quote)
    payload = {
        "botId": bot_id, "email": owner.email, "offerAccepted": True,
        "confirmedAmountRub": 990, "product": "pro", "cardId": "offline",
    }
    for path in ("/api/billing/checkout", "/api/billing/activate-bot"):
        mismatch = await dashboard.post(path, json={**payload, "platform": other})
        assert mismatch.status_code == 409
    api._receipt_owner.assert_not_awaited()
    api.create_checkout.assert_not_awaited()
    api.create_recurring_payment.assert_not_awaited()

    for path in ("/api/billing/checkout", "/api/billing/activate-bot"):
        response = await dashboard.post(path, json=payload)
        assert response.status_code == 200
        quote.assert_called_once_with("sales_funnel", {platform})
        quote.reset_mock()
    for process in (api.create_checkout, api.create_recurring_payment):
        process.assert_awaited_once()
        values = process.await_args.kwargs
        assert values["bot_id"] == bot_id and values["amount_rub"] == 990
        assert values["offer_accepted"] and not values["auto_renew"]


async def test_telegram_token_ownership_before_webhook_and_same_bot_rotation(dashboard, monkeypatch):
    import aiogram

    bot_id = (await dashboard.post("/api/bots", json={})).json()["id"]
    telegram = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(id=77, username="shop_bot")),
        set_webhook=AsyncMock(),
    )
    monkeypatch.setattr(aiogram, "Bot", lambda **kwargs: telegram)
    monkeypatch.setattr(api, "get_bot_by_tg_id", AsyncMock(return_value=SimpleNamespace(id=bot_id + 1)))
    path = f"/api/bots/{bot_id}"
    assert (await dashboard.patch(path, json={"token": "offline"})).status_code == 409
    telegram.set_webhook.assert_not_awaited()
    assert not (await api.get_bot_by_id(bot_id)).bot_token_enc

    api.get_bot_by_tg_id.return_value = None
    for token in ("first", "replacement"):
        response = await dashboard.patch(path, json={"token": token, "platform": "telegram"})
        assert response.status_code == 200
        saved = await api.get_bot_by_id(bot_id)
        assert saved.tg_bot_id == 77 and saved.platform == "telegram"
        assert crypto.decrypt(saved.bot_token_enc) == token
        api.get_bot_by_tg_id.return_value = saved
    assert telegram.set_webhook.await_count == 2


async def test_foreign_owner_cannot_read_or_change_a_draft(dashboard):
    bot_id = (await dashboard.post("/api/bots", json={"platform": "max"})).json()["id"]
    api.create_user_if_not_exists.return_value = SimpleNamespace(id=111)
    path = f"/api/bots/{bot_id}"
    assert (await dashboard.get(path)).status_code == 404
    assert (await dashboard.patch(path, json={"displayName": "Changed"})).status_code == 404
    assert (await dashboard.post(path + "/max", json={"token": "offline"})).status_code == 404
    assert (await api.get_bot_by_id(bot_id)).display_name != "Changed"
