"""Offline contract for owner and explicitly scoped admin bot integrations."""
import json

import httpx
import pytest
from aiogram.methods import GetMe, SetWebhook
from aiogram.types import User as TgUser

from conftest import headers
import api_router
import main
import max_router
from services.max_api import MaxAPI
from test_dashboard_journeys import ADMIN, OWNER, OTHER, draft, want

pytestmark = pytest.mark.anyio
MAX_KEY = "only-synthetic-max-secret"


async def admin_target(qa, user_id, bot_id):
    users = want(await qa.api.get("/api/admin/users", headers=headers(ADMIN)))["users"]
    owner = next(user for user in users if user["telegram_id"] == user_id)
    return owner["id"], f"/api/admin/users/{owner['id']}/bots/{bot_id}/integrations"


def max_transport(monkeypatch, response=None, subscribe_response=None):
    seen = []

    def respond(request):
        assert request.url.host == "platform-api2.max.ru"
        assert request.headers["Authorization"] == MAX_KEY
        assert request.url.query == b""
        seen.append((request.method, request.url.path))
        if request.url.path == "/me":
            return response or httpx.Response(200, json={
                "user_id": 467826, "is_bot": True, "username": "synthetic_max_bot",
            })
        assert request.url.path == "/subscriptions"
        assert request.method == "POST"
        webhook = json.loads(request.content)
        assert webhook["url"].startswith("https://example.test/webhook/max/")
        assert webhook["secret"] and webhook["secret"] != MAX_KEY
        return subscribe_response or httpx.Response(200, json={"success": True})

    monkeypatch.setattr(max_router, "MaxAPI", lambda token: MaxAPI(
        token, client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    ))
    return seen


async def test_admin_can_connect_the_exact_users_max_bot_without_becoming_its_owner(qa, monkeypatch):
    first = await draft(qa, "max", OWNER)
    second = await draft(qa, "max", OTHER)
    owner_id, scoped = await admin_target(qa, OWNER, first["id"])
    other_id, other_scoped = await admin_target(qa, OTHER, second["id"])
    seen = max_transport(monkeypatch)
    ordinary = f"/api/bots/{first['id']}/max"
    payload = {"token": MAX_KEY}

    want(await qa.api.post(ordinary, headers=headers(ADMIN), json=payload), 404)
    want(await qa.api.post(scoped+"/max", headers=headers(OWNER), json=payload), 403)
    want(await qa.api.post(other_scoped.replace(f"/bots/{second['id']}/", f"/bots/{first['id']}/")+"/max",
                           headers=headers(ADMIN), json=payload), 404)
    assert not seen

    attached = want(await qa.api.post(scoped+"/max", headers=headers(ADMIN), json=payload))
    assert attached == {"connected": True, "botId": first["id"], "maxBotId": "467826", "username": "synthetic_max_bot",
                        "botUrl": "https://max.ru/synthetic_max_bot"}
    assert seen == [("GET", "/me"), ("POST", "/subscriptions")]
    assert want(await qa.api.get(ordinary, headers=headers(OWNER)))["connected"]
    assert want(await qa.api.get(f"/api/bots/{second['id']}/max", headers=headers(OTHER)))["connected"] is False
    assert [b["id"] for b in want(await qa.api.get("/api/bots", headers=headers(OWNER)))["bots"]] == [first["id"]]
    audit = want(await qa.api.get("/api/admin/audit-log", headers=headers(ADMIN)))["entries"]
    entry, = [entry for entry in audit if entry["action"] == "bot_max_connection_changed"]
    assert entry["actor_telegram_id"] == ADMIN and entry["target_id"] == str(first["id"])
    assert entry["details"] == {"owner_id": owner_id, "platform": "max"}
    assert other_id != owner_id and MAX_KEY not in str(audit)


@pytest.mark.parametrize(("upstream_status", "expected_status", "message"), [
    (401, 400, "Токен MAX недействителен"),
    (403, 400, "MAX не разрешил проверить бота"),
    (404, 502, "MAX не нашёл бота по этому токену"),
    (429, 502, "MAX временно ограничил запросы"),
])
async def test_owners_see_distinct_max_failures_without_upstream_secrets(
    qa, monkeypatch, upstream_status, expected_status, message,
):
    bot = await draft(qa, "max")
    seen = max_transport(monkeypatch, httpx.Response(upstream_status, json={
        "message": f"provider debug: {MAX_KEY}", "code": "private-code",
    }))
    result = await qa.api.post(f"/api/bots/{bot['id']}/max", headers=headers(OWNER), json={"token": MAX_KEY})
    assert message in want(result, expected_status)["message"]
    assert MAX_KEY not in result.text and "private-code" not in result.text
    assert seen == [("GET", "/me")]
    assert want(await qa.api.get(f"/api/bots/{bot['id']}/max", headers=headers(OWNER)))["connected"] is False


async def test_failed_registration_leaves_no_connection_or_fake_admin_success_audit(qa, monkeypatch):
    bot = await draft(qa, "max")
    owner_id, scoped = await admin_target(qa, OWNER, bot["id"])
    seen = max_transport(monkeypatch, subscribe_response=httpx.Response(200, json={
        "success": False, "code": "not.found", "message": MAX_KEY,
    }))
    result = await qa.api.post(scoped+"/max", headers=headers(ADMIN), json={"token": MAX_KEY})
    assert "MAX распознал бота, но не принял вебхук" in want(result, 502)["message"]
    assert MAX_KEY not in result.text
    assert seen == [("GET", "/me"), ("POST", "/subscriptions")]
    assert want(await qa.api.get(f"/api/bots/{bot['id']}/max", headers=headers(OWNER)))["connected"] is False
    audit = want(await qa.api.get("/api/admin/audit-log", headers=headers(ADMIN)))["entries"]
    assert all(entry["action"] != "bot_max_connection_changed" for entry in audit)


async def test_admin_connects_telegram_and_configures_cashier_on_the_specified_bot(qa, monkeypatch):
    bot = await draft(qa, "telegram")
    max_bot = await draft(qa, "max")
    neighbour = await draft(qa, "telegram", OTHER)
    owner_id, scoped = await admin_target(qa, OWNER, bot["id"])
    _, max_scoped = await admin_target(qa, OWNER, max_bot["id"])
    other_id, _ = await admin_target(qa, OTHER, neighbour["id"])
    tg_token = "7654321:synthetic_only_fixture"
    credentials = {"shop_id": "123", "secret_key": "test_only_card_not_charged"}
    cashier = {"paymentProvider": "yookassa", "paymentCreds": credentials}
    calls = []

    async def telegram_session(client, method, **_kwargs):
        calls.append(type(method).__name__)
        if isinstance(method, GetMe):
            return TgUser(id=7654321, username="synthetic_tg_bot", first_name="Synthetic", is_bot=True)
        assert isinstance(method, SetWebhook) and method.url.endswith(f"/webhook/bots/{bot['id']}")
        assert method.drop_pending_updates is False
        return True

    async def validate(provider, sent):
        assert provider == "yookassa"
        assert sent["shop_id"] == "123" and sent["secret_key"] == credentials["secret_key"]
        calls.append("validate_only")
        return True, "Offline"

    monkeypatch.setattr(main.app.state, "session", telegram_session)
    monkeypatch.setattr(api_router, "validate_payment_credentials", validate)
    admin = headers(ADMIN)
    path = f"/api/bots/{bot['id']}"

    want(await qa.api.patch(scoped, headers=headers(OTHER), json=cashier), 403)
    want(await qa.api.patch(scoped.replace(f"/users/{owner_id}/", f"/users/{other_id}/"),
                            headers=admin, json=cashier), 404)
    want(await qa.api.patch(path, headers=admin, json=cashier), 403)
    want(await qa.api.patch(scoped, headers=admin, json={**cashier, "token": tg_token}), 422)
    want(await qa.api.patch(max_scoped, headers=admin, json={"token": tg_token}), 409)
    assert not calls

    tg = want(await qa.api.patch(scoped, headers=admin, json={"token": tg_token}))
    assert tg["username"] == "synthetic_tg_bot" and not tg["hasPaymentCredentials"]
    assert "tokenPreview" not in tg and tg_token not in str(tg)
    cash = want(await qa.api.patch(scoped, headers=admin, json=cashier))
    assert cash["hasPaymentCredentials"] and cash["username"] == "synthetic_tg_bot"
    assert "paymentCredentialsPreview" not in cash and credentials["secret_key"] not in str(cash)
    assert calls == ["GetMe", "SetWebhook", "validate_only"]
    assert want(await qa.api.get(path, headers=headers(OWNER)))["hasPaymentCredentials"]
    assert not want(await qa.api.get(f"/api/bots/{neighbour['id']}", headers=headers(OTHER)))["hasPaymentCredentials"]
    entries = want(await qa.api.get("/api/admin/audit-log", headers=admin))["entries"]
    actions = {entry["action"]: entry for entry in entries}
    for action in ("bot_telegram_connection_changed", "bot_cashier_connection_changed"):
        assert actions[action]["details"]["owner_id"] == owner_id
        assert actions[action]["target_id"] == str(bot["id"]) and actions[action]["actor_telegram_id"] == ADMIN
    assert credentials["secret_key"] not in str(entries) and tg_token not in str(entries)



@pytest.mark.parametrize("kind", ["pending_order", "paid_order", "subscription"])
async def test_admin_cannot_overwrite_cashier_with_customer_payment_history(
    qa, monkeypatch, kind,
):
    from uuid import uuid4

    from database.models import ClientPayment, Lead, Subscription

    bot = await draft(qa, "max")
    owner_id, scoped = await admin_target(qa, OWNER, bot["id"])
    cashier = {"paymentProvider": "yookassa", "paymentCreds": {
        "shop_id": "123", "secret_key": "test_only_card_not_charged",
    }}
    checks = []

    async def verify(*args):
        checks.append(args)
        return True, "Offline"

    monkeypatch.setattr(api_router, "validate_payment_credentials", verify)
    admin = headers(ADMIN)
    want(await qa.api.patch(scoped, headers=admin, json=cashier))
    checks.clear()
    malformed = await qa.api.patch(scoped, headers=admin, json={
        "paymentProvider": "yookassa",
        "paymentCreds": {"synthetic_secret_as_wrong_key": 123},
    })
    want(malformed, 422)
    assert "synthetic_secret_as_wrong_key" not in malformed.text
    async with qa.db.begin() as s:
        lead = Lead(bot_id=bot["id"], telegram_id=80811, agreed_to_tos=True)
        s.add(lead)
        await s.flush()
        if kind == "subscription":
            s.add(Subscription(bot_id=bot["id"], lead_id=lead.id, amount=599,
                               provider="yookassa", status="active"))
        else:
            s.add(ClientPayment(bot_id=bot["id"], lead_id=lead.id, tariff_id="fixture_tariff",
                                tariff_snapshot={}, amount=599, provider="yookassa",
                                status="pending" if kind == "pending_order" else "succeeded",
                                idempotence_key=str(uuid4())))

    replacement = {"paymentProvider": "robokassa", "paymentCreds": {
        "merchant_login": "synthetic", "password_1": "synthetic_one", "password_2": "synthetic_two",
    }}
    assert "Реквизиты не изменены" in want(
        await qa.api.patch(scoped, headers=admin, json=replacement), 409,
    )["message"]
    assert not checks
    canonical = want(await qa.api.get(f"/api/bots/{bot['id']}", headers=headers(OWNER)))
    assert canonical["paymentProvider"] == "yookassa" and canonical["hasPaymentCredentials"]
    audit = want(await qa.api.get("/api/admin/audit-log", headers=admin))["entries"]
    entry, = [e for e in audit if e["action"] == "bot_cashier_connection_changed"]
    assert entry["details"] == {"owner_id": owner_id, "provider": "yookassa"}




async def test_admin_cashier_rechecks_history_after_provider_validation(qa, monkeypatch):
    from uuid import uuid4

    from database.models import ClientPayment, Lead

    bot = await draft(qa, "max")
    _, scoped = await admin_target(qa, OWNER, bot["id"])

    async def verify(*args):
        # A payment may appear between the read-only preflight and credential commit.
        async with qa.db.begin() as s:
            lead = Lead(bot_id=bot["id"], telegram_id=80812, agreed_to_tos=True)
            s.add(lead)
            await s.flush()
            s.add(ClientPayment(bot_id=bot["id"], lead_id=lead.id, tariff_id="fixture_tariff",
                                tariff_snapshot={}, amount=599, provider="yookassa",
                                status="pending", idempotence_key=str(uuid4())))
        return True, "Offline"

    monkeypatch.setattr(api_router, "validate_payment_credentials", verify)
    admin = headers(ADMIN)
    cashier = {"paymentProvider": "yookassa", "paymentCreds": {
        "shop_id": "123", "secret_key": "test_only_card_not_charged",
    }}
    want(await qa.api.patch(scoped, headers=admin, json=cashier), 409)
    profile = want(await qa.api.get(f"/api/bots/{bot['id']}", headers=headers(OWNER)))
    assert not profile["hasPaymentCredentials"]
    assert not want(await qa.api.get("/api/admin/audit-log", headers=admin))["entries"]


async def test_admin_rotates_same_active_telegram_identity_without_data_loss(qa, monkeypatch):
    from database.models import BotConfig
    from services.security import crypto

    bot = await draft(qa, "telegram")
    _, scoped = await admin_target(qa, OWNER, bot["id"])
    token = "7654321:fixture_new_token"
    schema = {"nodes": [{"id": "welcome", "mediaFileId": "fixture"}]}
    async with qa.db.begin() as s:
        row = await s.get(BotConfig, bot["id"])
        row.tg_bot_id = 7654321
        row.username = "synthetic_tg_bot"
        row.bot_token_enc = crypto.encrypt("7654321:fixture_old_token")
        row.status = "active"
        row.lifecycle_status = "published"
        row.media_sync_done = True
        row.offer_file_id = "fixture_offer"
        row.funnel_schema = schema
    reached = []

    async def telegram_session(client, method, **_kwargs):
        reached.append(type(method).__name__)
        if isinstance(method, GetMe):
            return TgUser(id=7654321, username="synthetic_tg_bot", first_name="Synthetic", is_bot=True)
        assert isinstance(method, SetWebhook) and method.drop_pending_updates is False
        return True

    monkeypatch.setattr(main.app.state, "session", telegram_session)
    got = want(await qa.api.patch(scoped, headers=headers(ADMIN), json={"token": token}))
    assert got["status"] == "active" and got["mediaSyncDone"] is True
    assert reached == ["GetMe", "SetWebhook"]
    async with qa.db() as s:
        updated = await s.get(BotConfig, bot["id"])
        assert updated.funnel_schema == schema and updated.offer_file_id == "fixture_offer"
        assert crypto.decrypt(updated.bot_token_enc) == token


async def test_admin_detects_new_telegram_identity_before_touching_external_webhook(qa, monkeypatch):
    from database.models import BotConfig
    from services.security import crypto

    bot = await draft(qa, "telegram")
    _, scoped = await admin_target(qa, OWNER, bot["id"])
    current = "7654321:fixture_earlier_attach"
    requested = "7654322:fixture_later_attach"

    async def telegram_session(client, method, **_kwargs):
        assert isinstance(method, GetMe), "stale request must not install a different external webhook"
        async with qa.db.begin() as s:
            row = await s.get(BotConfig, bot["id"])
            row.tg_bot_id = 7654321
            row.username = "first"
            row.bot_token_enc = crypto.encrypt(current)
        return TgUser(id=7654322, username="second", first_name="Synthetic", is_bot=True)

    monkeypatch.setattr(main.app.state, "session", telegram_session)
    admin = headers(ADMIN)
    assert "другому Telegram-боту" in want(
        await qa.api.patch(scoped, headers=admin, json={"token": requested}), 409,
    )["message"]
    assert want(await qa.api.get(f"/api/bots/{bot['id']}", headers=headers(OWNER)))["username"] == "first"
    assert not want(await qa.api.get("/api/admin/audit-log", headers=admin))["entries"]
