"""Regression tests for the BotFlow overview's user-based conversion metric."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine

import api_router
from database.requests import client_payment_rq


def test_overview_counts_buyers_once_but_keeps_renewal_sales(monkeypatch):
    asyncio.run(check_overview_metrics(monkeypatch))


async def check_overview_metrics(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE leads (id integer primary key, bot_id integer, "
            "current_step_id text, is_archived boolean)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE client_payments (id integer primary key, bot_id integer, "
            "lead_id integer, amount numeric(10,2), status text)"
        )
        conn.exec_driver_sql(
            "INSERT INTO leads VALUES (?, ?, ?, ?)",
            [(1, 21, "offer", 0), (2, 21, "offer", 0), (3, 21, "node_start", 0),
             (4, 21, "offer", 1), (5, 33, "offer", 0)],
        )
        conn.exec_driver_sql(
            "INSERT INTO client_payments VALUES (?, ?, ?, ?, ?)",
            [
                (1, 21, 1, 1, "succeeded"),
                (2, 21, 1, 1, "succeeded"),  # first renewal
                (3, 21, 1, 1, "succeeded"),  # second renewal
                (4, 21, 2, 1, "succeeded"),
                (5, 21, 3, 1, "pending"),
                (6, 21, 4, 900, "succeeded"),  # archived lead
                (7, 33, 5, 500, "succeeded"),  # unrelated bot
            ],
        )

        async def execute(query):
            return conn.execute(query)

        @asynccontextmanager
        async def session():
            yield SimpleNamespace(execute=execute)

        monkeypatch.setattr(client_payment_rq, "async_session", session)
        owned = AsyncMock()
        monkeypatch.setattr(api_router, "get_owned_bot", owned)

        app = FastAPI()
        app.include_router(api_router.api_router)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/bots/21/stats")
            assert response.status_code == 200
            result = response.json()

        assert result["views"] == 3
        assert result["clicks"] == 2
        assert result["paid_users"] == result["funnel_data"][2]["value"] == 2
        assert result["conversion"] == 66.7
        assert result["sales"] == 4
        assert result["revenue"] == 4

        # A free access grant must not convert the remaining lead into a payer.
        conn.exec_driver_sql(
            "INSERT INTO client_payments VALUES (8, 21, 3, 0, 'succeeded')"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/bots/21/stats")
            assert response.status_code == 200
            result = response.json()
            assert result["paid_users"] == 2
            assert result["conversion"] == 66.7
            assert result["revenue"] == 4

            response = await client.get("/api/bots/999/stats")
            assert response.status_code == 200
            empty = response.json()
            assert empty["views"] == empty["paid_users"] == empty["conversion"] == 0
