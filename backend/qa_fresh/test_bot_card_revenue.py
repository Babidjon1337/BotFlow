"""Synthetic confirmed receipts through the same auth and bot-list routes as the Mini App."""

import json
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import event

from database import models
from database.requests import client_payment_rq
from conftest import headers, signed


pytestmark = pytest.mark.anyio
OWNER = 94421
OTHER = 94422
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
FIRST = datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc)
DAYS = [(FIRST + timedelta(days=index, hours=3)).date() for index in range(7)]
BOUNDS = tuple(FIRST + timedelta(days=index) for index in range(8))


def cents(values):
    return [{"date": date.isoformat(), "revenueMinor": value} for date, value in zip(DAYS, values)]


def bot_id(rows, bot):
    return next(row for row in rows if row["id"] == bot.id)


def payment(bot, lead, amount, paid_at, status="succeeded", currency="RUB"):
    return models.ClientPayment(
        bot_id=bot.id,
        lead_id=lead.id,
        tariff_id="offline",
        tariff_snapshot={"name": "Synthetic payment"},
        provider="yookassa",
        amount=Decimal(amount),
        currency=currency,
        status=status,
        paid_at=paid_at,
        created_at=FIRST - timedelta(days=14),
        idempotence_key=str(uuid4()),
    )


@pytest.fixture
async def trend_store(qa, monkeypatch):
    monkeypatch.setattr(client_payment_rq, "_bot_card_revenue_window", lambda: (NOW, tuple(DAYS), BOUNDS))
    async with qa.db.begin() as s:
        owner = models.User(telegram_id=OWNER)
        other = models.User(telegram_id=OTHER)
        s.add_all([owner, other])
        await s.flush()

        def bot(name, user=owner, provider="yookassa", status="active"):
            return models.BotConfig(owner_id=user.id, display_name=name, status=status,
                                    payment_provider=provider, platform="telegram")

        a, b, empty, unavailable, draft, foreign = (
            bot("Ровный старт"), bot("Поздние продажи"), bot("Пустая неделя"),
            bot("Нет даты оплаты"), bot("Черновик без кассы", provider=None, status="inactive"),
            bot("Чужой бот", user=other),
        )
        s.add_all([a, b, empty, unavailable, draft, foreign])
        await s.flush()
        identity = 77881
        a_lead, b_lead, no_date_lead, other_lead = (
            models.Lead(bot_id=cfg.id, telegram_id=identity) for cfg in [a, b, unavailable, foreign]
        )
        archived = models.Lead(bot_id=a.id, telegram_id=identity+1, is_archived=True)
        s.add_all([a_lead,b_lead,no_date_lead,other_lead,archived])
        await s.flush()

        s.add_all([
            # Old invoice creation dates must not move actual receipts out of the selected week.
            payment(a,a_lead,"10.50",FIRST),
            payment(a,a_lead,"4.25",FIRST+timedelta(days=1, microseconds=-1)),
            payment(a,a_lead,"2.75",FIRST+timedelta(days=1)),
            payment(a,a_lead,"9.00",FIRST-timedelta(microseconds=1)),
            payment(a,a_lead,"0.00",FIRST+timedelta(days=3)),
            payment(a,a_lead,"7.00",NOW+timedelta(minutes=1)),
            payment(a,a_lead,"15.00",NOW,"refunded"),
            payment(a,a_lead,"15.00",None,"refunded"),
            payment(a,a_lead,"18.00",NOW,"pending"),
            payment(a,a_lead,"16.00",NOW,"canceled"),
            payment(a,archived,"99.00",None),
            # Protect against inconsistent dual foreign keys; both owner and bot isolation matter.
            payment(a,other_lead,"80.00",NOW),
            payment(b,b_lead,"32.23",NOW),
            payment(b,b_lead,"3.77",NOW-timedelta(days=1)),
            payment(unavailable,no_date_lead,"11.00",None),
            payment(foreign,other_lead,"931.00",NOW),
        ])
    return a, b, empty, unavailable, draft, foreign


async def test_bot_list_and_auth_aggregate_real_daily_revenue_in_one_query(qa, trend_store):
    a, b, empty, unavailable, draft, foreign = trend_store
    statements = []

    def sql(_conn, _cursor, statement, _params, _ctx, _many):
        if "from client_payments join leads" in " ".join(statement.lower().split()):
            statements.append(statement)

    engine = qa.db.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", sql)
    try:
        boot = await qa.api.post("/api/auth", json={"init_data": signed(OWNER)})
        assert boot.status_code == 200, boot.text
        assert len(statements) == 1
        statements.clear()
        resp = await qa.api.get("/api/bots", headers=headers(OWNER))
        assert resp.status_code == 200, resp.text
        assert len(statements) == 1
    finally:
        event.remove(engine, "before_cursor_execute", sql)

    rows = boot.json()["bots"]
    assert {row["id"]: row["revenue7d"] for row in rows} == {
        row["id"]: row["revenue7d"] for row in resp.json()["bots"]
    }
    assert {row["id"] for row in rows} == {a.id,b.id,empty.id,unavailable.id,draft.id}
    assert bot_id(rows,a)["revenue7d"] == cents([1475,275,0,0,0,0,0])
    assert bot_id(rows,b)["revenue7d"] == cents([0,0,0,0,0,377,3223])
    assert bot_id(rows,empty)["revenue7d"] == cents([0]*7)
    assert bot_id(rows,draft)["revenue7d"] == cents([0]*7)
    assert bot_id(rows,unavailable)["revenue7d"] is None
    assert (bot_id(rows,a)["sales"], bot_id(rows,a)["revenue"]) == (6,33.50)
    assert (bot_id(rows,b)["sales"], bot_id(rows,b)["revenue"]) == (2,36.00)
    assert (bot_id(rows,unavailable)["sales"], bot_id(rows,unavailable)["revenue"]) == (1,11.00)
    other_bots = (await qa.api.get("/api/bots", headers=headers(OTHER))).json()["bots"]
    assert len(other_bots) == 1 and other_bots[0]["id"] == foreign.id
    assert other_bots[0]["revenue7d"] == cents([0,0,0,0,0,0,93100])
    browser_input = os.environ.get("BOTFLOW_QA_TREND_DATA")
    if browser_input:
        Path(browser_input).write_text(json.dumps(boot.json(), ensure_ascii=False), encoding="utf-8")


async def test_crm_archive_zeros_card_trend_but_keeps_all_financial_records(qa, trend_store):
    a, b, _, unavailable, *_ = trend_store
    cleared = await qa.api.delete(f"/api/bots/{a.id}/leads", headers=headers(OWNER))
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["revenue7d"] == cents([0]*7)
    cleared_undated = await qa.api.delete(f"/api/bots/{unavailable.id}/leads", headers=headers(OWNER))
    assert cleared_undated.status_code == 200, cleared_undated.text
    assert cleared_undated.json()["revenue7d"] == cents([0]*7)
    rows = (await qa.api.get("/api/bots", headers=headers(OWNER))).json()["bots"]
    assert bot_id(rows,a)["revenue7d"] == cents([0]*7)
    assert (bot_id(rows,a)["sales"],bot_id(rows,a)["revenue"]) == (0,0)
    assert bot_id(rows,unavailable)["revenue7d"] == cents([0]*7)
    assert bot_id(rows,b)["revenue7d"][-1]["revenueMinor"] == 3223
    async with qa.db() as s:
        from sqlalchemy import func, select
        count = await s.scalar(select(func.count(models.ClientPayment.id)).where(models.ClientPayment.bot_id == a.id))
        assert count == 12


def test_window_has_seven_moscow_dates_and_exclusive_utc_limits():
    as_of, days, bounds = client_payment_rq._bot_card_revenue_window()
    assert len(days) == 7 and len(bounds) == 8
    for index, day in enumerate(days):
        assert bounds[index + 1] - bounds[index] == timedelta(days=1)
        assert bounds[index].astimezone(client_payment_rq._MOSCOW).date() == day
        assert bounds[index].hour == 21
    assert bounds[-2] <= as_of < bounds[-1]
