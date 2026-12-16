from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from database.requests import client_payment_rq


@pytest.mark.anyio
async def test_delivery_retry_reclaims_expired_leases_without_requeueing_terminated_access(monkeypatch):
    engine = create_engine("sqlite://")
    ids = {key: uuid4() for key in ("buyer", "owner", "both", "unpaid", "leased", "terminated", "terminated_notice")}
    past, future = "2001-01-01 00:00:00", "2099-01-01 00:00:00"
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE client_payments (id text primary key, status text, tariff_snapshot json, "
            "fulfillment_status text, fulfillment_next_retry_at datetime, owner_notification_status text, "
            "owner_notification_next_retry_at datetime, paid_at datetime)"
        )
        conn.exec_driver_sql(
            "INSERT INTO client_payments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (ids["buyer"].hex, "succeeded", "{}", "processing", past, "succeeded", None, past),
                (ids["owner"].hex, "succeeded", "{}", "succeeded", None, "processing", past, past),
                (ids["both"].hex, "succeeded", "{}", "processing", past, "processing", past, past),
                (ids["unpaid"].hex, "pending", "{}", "processing", past, "processing", past, past),
                (ids["leased"].hex, "succeeded", "{}", "processing", future, "processing", future, past),
                (ids["terminated"].hex, "succeeded", '{"subscription_terminated_at":"2000-01-01"}',
                 "retry", past, "succeeded", None, past),
                (ids["terminated_notice"].hex, "succeeded", '{"subscription_terminated_at":"2000-01-01"}',
                 "retry", past, "pending", None, past),
            ],
        )

        async def scalars(statement):
            return conn.execute(statement).scalars()

        @asynccontextmanager
        async def session():
            yield SimpleNamespace(scalars=scalars)

        monkeypatch.setattr(client_payment_rq, "async_session", session)
        due = await client_payment_rq.get_due_client_payment_delivery_ids()

    assert len(due) == 4
    assert set(due) == {ids[key] for key in ("buyer", "owner", "both", "terminated_notice")}
