"""Signed Integrations entry points, scoped targets, rollback and safe responses."""

import httpx
import pytest
from aiogram.methods import GetMe, SetWebhook
from aiogram.types import User as TgUser

from conftest import headers, signed
from database.models import BotConfig, MaxBotConnection
import main
import max_router
from services.max_api import MaxAPI
from services.security import crypto
from test_admin_integrations import admin_target
from test_dashboard_journeys import ADMIN, OTHER, OWNER, draft, want

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("platform", ["max", "telegram"])
@pytest.mark.parametrize("as_admin", [False, True])
async def test_inline_token_from_exact_signed_workspace(qa, monkeypatch, platform, as_admin):
    if as_admin:
        # A dashboard sign-in stores the authoritative nickname; creating a
        # synthetic draft directly without sign-in leaves it unset.
        want(await qa.api.post("/api/auth", json={"initData": signed(OWNER)}))
    bot = await draft(qa, platform, OWNER, "Target")
    other = await draft(qa, platform, OTHER, "Neighbour")
    wrong_platform = "telegram" if platform == "max" else "max"
    opposite = await draft(qa, wrong_platform, OWNER, "Wrong Messenger")
    owner_id, scoped = await admin_target(qa, OWNER, bot["id"])
    other_id, _ = await admin_target(qa, OTHER, other["id"])
    bot_path = f"/api/bots/{bot['id']}"
    own = headers(OWNER)
    admin = headers(ADMIN)
    token = "7654321:synthetic-token-never-valid"
    seen = []

    def max_transport(req):
        assert req.headers["authorization"] == token
        seen.append((req.method, req.url.path))
        if req.url.path == "/me":
            return httpx.Response(200, json={"user_id": 7654321, "is_bot": True, "username": "fixture_max"})
        assert req.url.path == "/subscriptions"
        assert f"https://example.test/webhook/max/{bot['id']}" in req.content.decode()
        return httpx.Response(200, json={"success": True})

    async def telegram_transport(_client, method, **_kwargs):
        seen.append(type(method).__name__)
        if isinstance(method, GetMe):
            return TgUser(id=7654321, first_name="Synthetic", is_bot=True, username="fixture_tg")
        assert isinstance(method, SetWebhook)
        assert method.url.endswith(f"/webhook/bots/{bot['id']}")
        return True

    monkeypatch.setattr(main.app.state, "session", telegram_transport)
    async with httpx.AsyncClient(transport=httpx.MockTransport(max_transport)) as wire:
        monkeypatch.setattr(max_router, "MaxAPI", lambda key: MaxAPI(key, client=wire))
        trusted = want(await qa.api.get(bot_path, headers=admin))
        assert trusted["adminIntegrationOwner"] == {
            "id": owner_id, "username": "test_only" if as_admin else None,
        }
        assert "tokenPreview" not in trusted and "paymentCredentialsPreview" not in trusted
        assert "adminIntegrationOwner" not in want(await qa.api.get(bot_path, headers=own))
        want(await qa.api.get(bot_path, headers=headers(OTHER)), 404)
        want(await qa.api.get(bot_path), 401)

        method, suffix = ("POST", "/max") if platform == "max" else ("PATCH", "")
        opposite_path = f"/api/admin/users/{owner_id}/bots/{opposite['id']}/integrations"
        payload = {"token": token}
        want(await qa.api.request(method, scoped + suffix, headers=own, json=payload), 403)
        want(await qa.api.request(method, scoped.replace(f"/users/{owner_id}/", f"/users/{other_id}/") + suffix,
                                  headers=admin, json=payload), 404)
        want(await qa.api.request(method, opposite_path + suffix, headers=admin, json=payload), 409)
        want(await qa.api.request(method, bot_path + suffix, headers=admin, json=payload),
             404 if platform == "max" else 403)
        assert not seen

        result = await qa.api.request(method, (scoped if as_admin else bot_path) + suffix,
                                      headers=admin if as_admin else own, json=payload)
        result_data = want(result)
        assert token not in result.text
        if platform == "max":
            assert result_data["botId"] == bot["id"] and result_data["connected"] is True
            assert seen == [("GET", "/me"), ("POST", "/subscriptions")]
        else:
            assert result_data["id"] == bot["id"] and result_data["username"] == "fixture_tg"
            assert seen == ["GetMe", "SetWebhook"]
        if as_admin:
            assert "tokenPreview" not in result_data

    async with qa.db() as session:
        target = await session.get(BotConfig, bot["id"])
        neighbour = await session.get(BotConfig, other["id"])
        assert target.owner_id == owner_id and target.platform == platform
        assert neighbour.owner_id == other_id and neighbour.bot_token_enc is None
        assert await session.get(MaxBotConnection, other["id"]) is None
        if platform == "max":
            assert target.bot_token_enc is None
            assert crypto.decrypt((await session.get(MaxBotConnection, bot["id"])).token_enc) == token
        else:
            assert crypto.decrypt(target.bot_token_enc) == token
            assert await session.get(MaxBotConnection, bot["id"]) is None
    own_list = want(await qa.api.get("/api/bots", headers=own))["bots"]
    assert {entry["id"] for entry in own_list} == {bot["id"], opposite["id"]}
    after = want(await qa.api.get(bot_path, headers=admin))
    assert after["adminIntegrationOwner"]["id"] == owner_id and "tokenPreview" not in after
    audit = want(await qa.api.get("/api/admin/audit-log", headers=admin))["entries"]
    connected = [entry for entry in audit if entry["action"] == f"bot_{platform}_connection_changed"]
    assert len(connected) == int(as_admin) and token not in str(audit)
    if as_admin:
        assert connected[0]["target_id"] == str(bot["id"]) and connected[0]["details"]["owner_id"] == owner_id


@pytest.mark.parametrize("platform", ["max", "telegram"])
async def test_archived_bot_no_longer_exposes_token_scope(qa, platform):
    bot = await draft(qa, platform, OWNER)
    _, scoped = await admin_target(qa, OWNER, bot["id"])
    path = f"/api/bots/{bot['id']}"
    async with qa.db.begin() as session:
        row = await session.get(BotConfig, bot["id"])
        row.status = "archived"
        row.lifecycle_status = "archived"
    assert "adminIntegrationOwner" not in want(await qa.api.get(path, headers=headers(ADMIN)))
    method, suffix = ("POST", "/max") if platform == "max" else ("PATCH", "")
    for endpoint, actor in [(path + suffix, OWNER), (scoped + suffix, ADMIN)]:
        want(await qa.api.request(method, endpoint, headers=headers(actor),
                                  json={"token": "7654321:synthetic-never-valid"}), 409)
