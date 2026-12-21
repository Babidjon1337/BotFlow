from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

import max_router
from services.security import crypto


@pytest.mark.anyio
async def test_max_connection_registers_webhook_and_hides_credentials(monkeypatch):
    async def get_owned_bot(bot_id, request):
        request.state.db_user = SimpleNamespace(id=12)
        return SimpleNamespace(id=bot_id, owner_id=12, platform="max", status="draft", tg_bot_id=None, bot_token_enc=None)

    api = SimpleNamespace(
        get_me=AsyncMock(return_value={"user_id": 9223372036854775807, "is_bot": True}),
        set_webhook=AsyncMock(),
    )

    async def save(**fields):
        assert fields["owner_id"] == 12
        assert fields["token"] == "bot-token"
        await fields["subscribe"](fields["webhook_secret"])
        return SimpleNamespace(max_bot_id=fields["max_bot_id"])

    monkeypatch.setattr(max_router, "get_owned_bot", get_owned_bot)
    monkeypatch.setattr(max_router, "save_max_bot_connection", save)
    monkeypatch.setattr(max_router, "MaxAPI", lambda token: api)
    monkeypatch.setattr(max_router, "WEBHOOK_URL", "https://hooks.example/")
    app = FastAPI()
    app.include_router(max_router.max_router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/api/bots/3/max", json={"token": "bot-token"})

    assert response.status_code == 200
    assert response.json() == {"connected": True, "botId": 3, "maxBotId": "9223372036854775807",
                               "username": None, "botUrl": None}
    url, secret, updates = api.set_webhook.await_args.args
    assert url == "https://hooks.example/webhook/max/3"
    assert secret and secret != "bot-token"
    assert {"bot_added", "message_created", "bot_started", "message_callback"} <= set(updates)


@pytest.mark.anyio
async def test_max_webhook_verifies_secret_before_registering_chat(monkeypatch):
    connection = SimpleNamespace(
        token_enc=crypto.encrypt("bot-token"), webhook_secret_enc=crypto.encrypt("hook-secret")
    )
    upsert_chat = AsyncMock()
    api = SimpleNamespace(get_chat=AsyncMock(return_value={"type": "chat", "title": "MAX Group"}))
    monkeypatch.setattr(max_router, "get_max_bot_connection", AsyncMock(return_value=connection))
    monkeypatch.setattr(max_router, "get_bot_by_id", AsyncMock(return_value=SimpleNamespace(
        platform="max", status="draft"
    )))
    monkeypatch.setattr(max_router, "upsert_connected_chat", upsert_chat)
    monkeypatch.setattr(max_router, "MaxAPI", lambda token: api)
    app = FastAPI()
    app.include_router(max_router.max_router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        payload = {"update_type": "bot_added", "chat_id": -123, "is_channel": False}
        denied = await client.post("/webhook/max/3", json=payload)
        assert denied.status_code == 403
        api.get_chat.assert_not_awaited()

        accepted = await client.post(
            "/webhook/max/3", json=payload, headers={"X-Max-Bot-Api-Secret": "hook-secret"}
        )
        assert accepted.status_code == 200

    upsert_chat.assert_awaited_once_with(bot_id=3, chat_id="-123", title="MAX Group", chat_type="group")
