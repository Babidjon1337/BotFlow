"""Admin ownership and deletion, through authenticated, network-isolated ASGI."""
from decimal import Decimal
from uuid import uuid4
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from conftest import headers, signed
from database.models import AdminAuditLog, BotConfig, Broadcast, ChatAccessGrant, ClientPayment, Lead, SaasPayment, User
from services.security import crypto
import main
from test_dashboard_journeys import ADMIN, OTHER, OWNER, draft, want

pytestmark = pytest.mark.anyio


async def user_id(qa, uid):
    await qa.api.post("/api/auth", json={"initData": signed(uid)})
    async with qa.db() as session:
        return await session.scalar(select(User.id).where(User.telegram_id == uid))


async def test_admin_creates_only_in_confirmed_owner_account_without_spending_allowances(qa):
    owner_id = await user_id(qa, OWNER)
    other_id = await user_id(qa, OTHER)
    path = f"/api/admin/users/{owner_id}/bots"
    async with qa.db.begin() as session:
        (await session.get(User, owner_id)).lifetime_slots = 1

    body = {"displayName": "  Gift shop  ", "platform": "max"}
    want(await qa.api.post(path, headers=headers(OWNER), json=body), 403)
    want(await qa.api.post("/api/bots", headers=headers(OWNER), json={**body, "ownerUserId": other_id}), 403)
    want(await qa.api.post(path, headers=headers(ADMIN), json={"displayName": "Gift shop"}), 422)
    want(await qa.api.post(path, headers=headers(ADMIN), json={**body, "platform": "vk"}), 422)
    want(await qa.api.post(path, headers=headers(ADMIN), json={**body, "token": "test-not-used"}), 422)
    want(await qa.api.post("/api/admin/users/9999/bots", headers=headers(ADMIN), json=body), 404)
    item = want(await qa.api.post(path, headers=headers(ADMIN), json=body), 201)
    bid = item["id"]
    assert item["owner_id"] == owner_id and item["status"] == "draft"
    assert item["platform"] == "max" and item["display_name"] == "Gift shop"
    assert not item["has_lifetime_license"] and not item["has_payment_credentials"]
    async with qa.db.begin() as session:
        (await session.get(User, other_id)).is_disabled = True
    want(await qa.api.post(f"/api/admin/users/{other_id}/bots", headers=headers(ADMIN), json=body), 409)
    mine = want(await qa.api.get("/api/bots", headers=headers(OWNER)))["bots"]
    assert [row["id"] for row in mine] == [bid]
    assert want(await qa.api.get("/api/bots", headers=headers(ADMIN)))["bots"] == []
    async with qa.db() as session:
        owner = await session.get(User, owner_id)
        assert owner.lifetime_slots == 1
        assert (await session.get(BotConfig, bid)).owner_id == owner_id
        audit = (await session.scalars(select(AdminAuditLog))).one()
        assert audit.target_id == str(bid) and audit.action == "bot_created_for_owner"
        assert audit.details == {"owner_id": owner_id, "platform": "max"}


async def test_cached_telegram_only_admin_form_remains_owner_scoped(qa):
    owner_id = await user_id(qa, OWNER)
    h = headers(ADMIN)
    payload = {"displayName": "Legacy draft", "ownerUserId": owner_id, "paymentCreds": {}, "offerUrl": ""}
    for credentials in ({"paymentCreds": {"shopId": "not-used"}}, {"token": "not-used"},
                        {"paymentProvider": "yookassa"}):
        want(await qa.api.post("/api/bots", headers=h, json={**payload, **credentials}), 422)
    bot = want(await qa.api.post("/api/bots", headers=h, json=payload))
    assert bot["platform"] == "telegram" and bot["status"] == "draft"
    assert [row["id"] for row in want(await qa.api.get("/api/bots", headers=headers(OWNER)))["bots"]] == [bot["id"]]
    assert want(await qa.api.get("/api/bots", headers=h))["bots"] == []


async def test_permanent_delete_requires_correct_profile_confirmation_and_has_no_spillover(qa):
    target = await draft(qa, name="Disposable draft")
    sibling = await draft(qa, name="Same owner remains")
    foreign = await draft(qa, user=OTHER, name="Other owner remains")
    owner_id = await user_id(qa, OWNER)
    other_id = await user_id(qa, OTHER)
    bid = target["id"]
    def path(uid):
        return f"/api/admin/users/{uid}/bots/{bid}/delete"

    want(await qa.api.post(path(owner_id), headers=headers(OWNER), json={"confirmBotId": bid}), 403)
    want(await qa.api.post(path(other_id), headers=headers(ADMIN), json={"confirmBotId": bid}), 404)
    want(await qa.api.post(path(owner_id), headers=headers(ADMIN), json={"confirmBotId": sibling["id"]}), 409)
    want(await qa.api.delete(f"/api/bots/{bid}", headers=headers(ADMIN)), 403)
    want(await qa.api.get(f"/api/bots/{bid}", headers=headers(OWNER)))
    result = want(await qa.api.post(path(owner_id), headers=headers(ADMIN), json={"confirmBotId": bid}))
    assert result["botId"] == bid
    want(await qa.api.post(path(owner_id), headers=headers(ADMIN), json={"confirmBotId": bid}), 404)
    want(await qa.api.get(f"/api/bots/{bid}", headers=headers(OWNER)), 404)
    async with qa.db() as session:
        survivors = {bot.id for bot in (await session.scalars(select(BotConfig))).all()}
        assert survivors == {sibling["id"], foreign["id"]}
        audit = (await session.scalars(select(AdminAuditLog))).one()
        assert audit.action == "bot_permanently_deleted" and audit.details["owner_id"] == owner_id


@pytest.mark.parametrize("kind", ["buyer", "billing", "active", "invite", "broadcast", "delivery"])
async def test_cannot_delete_financial_or_active_bot_from_any_route(qa, kind):
    target = await draft(qa, name=kind)
    bid = target["id"]
    owner_id = await user_id(qa, OWNER)
    record = uuid4()
    async with qa.db.begin() as session:
        if kind in {"buyer", "invite", "delivery"}:
            lead = Lead(bot_id=bid, telegram_id=300, first_name="Synthetic")
            session.add(lead)
            await session.flush()
            session.add(ClientPayment(id=record, bot_id=bid, lead_id=lead.id, tariff_id="a",
                                      tariff_snapshot={}, amount=Decimal("10" if kind == "buyer" else "0"), currency="RUB",
                                      status="succeeded", provider="yookassa" if kind == "buyer" else "free",
                                      fulfillment_status="pending" if kind == "delivery" else "succeeded",
                                      owner_notification_status="succeeded", idempotence_key="mock-client"))
            if kind == "invite":
                session.add(ChatAccessGrant(
                    bot_id=bid, lead_id=lead.id, client_payment_id=record, chat_id="-11",
                    invite_link="https://example.test/fixture-invite", status="issued",
                ))
        elif kind == "billing":
            session.add(SaasPayment(id=record, user_id=owner_id, bot_id=bid, product="bot",
                                    amount=5, currency="RUB", status="pending", idempotence_key="mock-saas"))
        elif kind == "broadcast":
            session.add(Broadcast(bot_id=bid, status="scheduled", text="Offline only"))
        else:
            bot = await session.get(BotConfig, bid)
            bot.status = "active"
            bot.lifecycle_status = "published"
    path = f"/api/admin/users/{owner_id}/bots/{bid}/delete"
    for r in (await qa.api.post(path, headers=headers(ADMIN), json={"confirmBotId": bid}),
              await qa.api.delete(f"/api/bots/{bid}", headers=headers(OWNER))):
        assert r.status_code == 409, r.text
    async with qa.db() as session:
        assert await session.get(BotConfig, bid)
        if kind in {"buyer", "invite", "delivery"}:
            assert await session.get(ClientPayment, record)
        if kind == "billing":
            assert await session.get(SaasPayment, record)

@pytest.mark.parametrize("hook_mode", ["same", "other", "failed"])
async def test_removal_only_detaches_this_botflow_webhook(qa, monkeypatch, hook_mode):
    from aiogram.methods import DeleteWebhook, GetWebhookInfo

    bot = await draft(qa, name="Connected test draft")
    bid = bot["id"]
    owner_id = await user_id(qa, OWNER)
    async with qa.db.begin() as s:
        row = await s.get(BotConfig, bid)
        row.tg_bot_id = 123456
        row.bot_token_enc = crypto.encrypt("123456:offline_fixture")
    methods = []
    async def transport(_bot, method, **_kwargs):
        methods.append(type(method))
        if isinstance(method, GetWebhookInfo):
            if hook_mode == "failed":
                raise RuntimeError("offline provider unavailable")
            url = f"https://example.test/webhook/bots/{bid}" if hook_mode == "same" else "https://different.example/webhook"
            return SimpleNamespace(url=url)
        assert isinstance(method, DeleteWebhook)
        return True
    monkeypatch.setattr(main.app.state, "session", transport, raising=False)

    r = await qa.api.post(f"/api/admin/users/{owner_id}/bots/{bid}/delete",
                          headers=headers(ADMIN), json={"confirmBotId": bid})
    assert r.status_code == (502 if hook_mode == "failed" else 200), r.text
    assert methods == ([GetWebhookInfo, DeleteWebhook] if hook_mode == "same" else [GetWebhookInfo])
    async with qa.db() as s:
        assert bool(await s.get(BotConfig, bid)) == (hook_mode == "failed")
