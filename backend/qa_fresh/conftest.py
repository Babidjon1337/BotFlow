"""Independent, network-locked API and bot check fixtures."""
import hashlib
import hmac
import json
import os
import socket
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import DateTime, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy import event

# Set before importing the app; never read/use a real credential.
assert os.environ.get("DATABASE_URL") == "sqlite+aiosqlite://"
assert os.environ.get("ENVIRONMENT") == "test"
import main
import api_router
from config import MAIN_BOT_TOKEN
from database.models import Base, ClientPayment


@compiles(JSONB, "sqlite")
def compile_jsonb(_obj, _compiler, **_kwargs):
    return "JSON"


def signed(user_id, *, age=0):
    fields = {
        "auth_date": str(int(time.time()) - age),
        "query_id": "fresh-offline-audit",
        "user": json.dumps({"id": user_id, "first_name": f"Tester {user_id}", "username": "test_only"},
                           separators=(",", ":"), ensure_ascii=False),
    }
    value = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    key = hmac.new(b"WebAppData", MAIN_BOT_TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(key, value.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def headers(user_id):
    return {"X-Telegram-Init-Data": signed(user_id)}


@pytest.fixture
async def qa(monkeypatch, tmp_path):
    def blocked(*_a, **_kw):
        raise AssertionError("This audit cannot connect to external systems")

    # Windows asyncio may make its own local socketpair; deny outbound addresses.
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex

    def guard(fn, sock, address):
        if sock.family in {socket.AF_INET, socket.AF_INET6} and not (
            isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}
        ):
            blocked()
        return fn(sock, address)

    monkeypatch.setattr(socket.socket, "connect", lambda sock, addr: guard(connect, sock, addr))
    monkeypatch.setattr(socket.socket, "connect_ex", lambda sock, addr: guard(connect_ex, sock, addr))
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path.joinpath('audit.sqlite3').as_posix()}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    # PostgreSQL defaults and UTC datetime behavior reproduced at the simulated DB boundary.
    defaults = {}
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if column.server_default and "::jsonb" in str(getattr(column.server_default,"arg","")):
                defaults[column] = column.server_default.arg
                column.server_default.arg = text("'[]'")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    finally:
        for column, default in defaults.items():
            column.server_default.arg = default

    def utc_load(_session, instance):
        for column in instance.__table__.columns:
            value = instance.__dict__.get(column.key)
            if isinstance(column.type, DateTime) and isinstance(value, datetime) and value.tzinfo is None:
                from sqlalchemy.orm.attributes import set_committed_value
                set_committed_value(instance, column.name, value.replace(tzinfo=timezone.utc))

    def reloaded(instance, _context, _columns):
        utc_load(None, instance)

    orders = iter(range(50001, 60000))
    def assign_order(_mapper, _connection, row):
        if row.provider_order_number is None:
            row.provider_order_number = next(orders)

    event.listen(Session, "loaded_as_persistent", utc_load)
    event.listen(Base, "refresh", reloaded, propagate=True)
    event.listen(ClientPayment, "before_insert", assign_order)
    # Only replace persistence/transport; production auth and handlers remain real.
    if "services.max_dialog" not in sys.modules:
        from services import max_dialog
    for name, module in tuple(sys.modules.items()):
        if name in {"main","api_router","max_router"} or name.startswith(("database.","services.")):
            if module is not None and hasattr(module, "async_session"):
                monkeypatch.setattr(module, "async_session", sessions)
    monkeypatch.setattr(api_router.event_bus, "publish_bot", AsyncMock())
    monkeypatch.setattr(api_router.event_bus, "publish_user", AsyncMock())
    monkeypatch.setattr(main.app.state, "session", None, raising=False)

    async def trace(response):
        dest=os.environ.get("BOTFLOW_QA_ROUTE_TRACE")
        if dest:
            item={"test":os.environ.get("PYTEST_CURRENT_TEST","").split(" ")[0],
                  "method":response.request.method,"route":response.request.url.path,
                  "status":response.status_code}
            with Path(dest).open("a",encoding="utf-8") as file:
                file.write(json.dumps(item,ensure_ascii=False)+"\n")
    try:
        async with AsyncClient(transport=ASGITransport(app=main.app, raise_app_exceptions=False),
                               base_url="http://offline.test",event_hooks={"response":[trace]}) as client:
            yield SimpleNamespace(api=client, db=sessions)
    finally:
        event.remove(Session, "loaded_as_persistent", utc_load)
        event.remove(Base, "refresh", reloaded)
        event.remove(ClientPayment, "before_insert", assign_order)
        await engine.dispose()