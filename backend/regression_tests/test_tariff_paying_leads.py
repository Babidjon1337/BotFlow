"""The tariff API keeps purchase counters but reports actual paying leads separately."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine

import api_router
from database.requests import tariff_rq


def test_tariff_cards_and_summary_count_unique_paying_leads(monkeypatch):
    asyncio.run(check_tariff_metrics(monkeypatch))


async def check_tariff_metrics(monkeypatch):
    bot_id = 4
    first = "b9c876c7-b501-4eba-9d6d-78baeefcaa3b"
    second = "9643bc0a-5e8b-48ce-8aff-128c63af9971"

    def tariff(tariff_id, buyers, revenue):
        return SimpleNamespace(
            id=tariff_id, bot_id=bot_id, name="Test offer", description=None,
            price=1, old_price=None, payment_type="recurring", recurring_period="1_day",
            sales_mode="auto", is_active=True, total_buyers=buyers, total_revenue=revenue,
        )

    tariffs = [tariff(first, 9, 20), tariff(second, 4, 10)]
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE leads (id integer primary key, bot_id integer, is_archived boolean)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE client_payments (id integer primary key, bot_id integer, lead_id integer, "
            "tariff_id text, amount numeric(10,2), status text)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE tariffs (id text primary key, bot_id integer, is_active boolean, "
            "total_buyers integer, total_revenue numeric(10,2))"
        )
        conn.exec_driver_sql(
            "INSERT INTO tariffs VALUES (?, ?, ?, ?, ?)",
            [(first, 4, 1, 9, 20), (second, 4, 1, 4, 10)],
        )
        conn.exec_driver_sql(
            "INSERT INTO leads VALUES (?, ?, ?)",
            [(1, 4, 0), (2, 4, 0), (3, 4, 0), (4, 4, 0), (5, 4, 1), (6, 8, 0)],
        )
        conn.exec_driver_sql(
            "INSERT INTO client_payments VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, 4, 1, first, 1, "succeeded"),
                (2, 4, 1, first, 1, "succeeded"),  # renewal by same lead
                (3, 4, 1, second, 1, "succeeded"),  # counted once across both tariffs
                (4, 4, 2, second, 1, "succeeded"),
                (5, 4, 3, first, 0, "succeeded"),  # free access
                (6, 4, 4, first, 1, "pending"),
                (7, 4, 5, first, 7, "succeeded"),  # archived
                (8, 4, 6, first, 1, "succeeded"),  # other bot's lead
                (9, 8, 3, first, 1, "succeeded"),  # other bot's payment
            ],
        )

        async def execute(query):
            return conn.execute(query)

        @asynccontextmanager
        async def session():
            yield SimpleNamespace(execute=execute)

        monkeypatch.setattr(tariff_rq, "async_session", session)
        monkeypatch.setattr(api_router, "get_owned_bot", AsyncMock(return_value=SimpleNamespace(funnel_schema=None)))
        monkeypatch.setattr(api_router, "list_tariffs_by_bot_id", AsyncMock(return_value=tariffs))
        monkeypatch.setattr(api_router, "get_tariff_by_id", AsyncMock(return_value=tariffs[0]))

        app = FastAPI()
        app.include_router(api_router.api_router)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/bots/4/tariffs")
            assert response.status_code == 200
            listing = response.json()
            assert [item["uniquePayingLeads"] for item in listing["tariffs"]] == [1, 2]
            assert [item["buyersCount"] for item in listing["tariffs"]] == [9, 4]
            assert [item["revenue"] for item in listing["tariffs"]] == [20, 10]
            assert listing["stats"]["uniquePayingLeads"] == 2  # not one plus two

            response = await client.get("/api/bots/4/tariffs/summary")
            assert response.status_code == 200
            assert response.json()["uniquePayingLeads"] == 2
            assert response.json()["buyersCount"] == 13
            assert response.json()["totalRevenue"] == 30

            response = await client.get(f"/api/bots/4/tariffs/{first}")
            assert response.status_code == 200
            assert response.json()["uniquePayingLeads"] == 1
