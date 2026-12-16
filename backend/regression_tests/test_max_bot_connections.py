from importlib import import_module

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database.requests import max_bot_rq
from services.security import crypto


@pytest.mark.anyio
async def test_max_connection_migration_and_storage(monkeypatch):
    migration = import_module(
        "database.migrations.versions.ce832b9fa1d4_add_max_bot_connections"
    )
    platform_migration = import_module(
        "database.migrations.versions.ca024df35adc_bot_platform"
    )
    engine = create_async_engine("sqlite+aiosqlite://")
    monkeypatch.setattr(
        max_bot_rq, "async_session", async_sessionmaker(engine, expire_on_commit=False)
    )

    def run_migration(connection, action):
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            action()

    try:
        async with engine.begin() as connection:
            await connection.execute(text("PRAGMA foreign_keys = ON"))
            await connection.execute(text(
                "CREATE TABLE bots (id INTEGER PRIMARY KEY, owner_id INTEGER, tg_bot_id BIGINT, "
                "bot_token_enc BLOB, status TEXT DEFAULT 'draft', username TEXT, media_sync_done BOOLEAN)"
            ))
            await connection.execute(text(
                "INSERT INTO bots (id, owner_id, tg_bot_id) VALUES "
                "(1, 10, 7000000000), (2, 20, NULL), (3, 10, NULL), (5, 10, NULL)"
            ))
            await connection.run_sync(run_migration, migration.upgrade)
            await connection.run_sync(run_migration, platform_migration.upgrade)
            # New MAX drafts have their platform selected before token binding.
            await connection.execute(text("UPDATE bots SET platform = 'max' WHERE id IN (2, 3)"))

        assert await max_bot_rq.get_max_bot_connection(1) is None

        async def save(bot_id, owner_id, max_bot_id, token="initial-token", subscribe=None):
            return await max_bot_rq.save_max_bot_connection(
                bot_id=bot_id,
                owner_id=owner_id,
                max_bot_id=max_bot_id,
                token=token,
                webhook_secret="secret",
                subscribe=subscribe,
            )

        assert await save(1, 20, 5000000000) is None
        assert await save(4, 10, 5000000000) is None
        with pytest.raises(max_bot_rq.MaxBotConnectionConflict):
            await save(1, 10, 5000000000)

        with pytest.raises(max_bot_rq.MaxBotConnectionConflict):
            await save(5, 10, 5000000000)  # Telegram draft with no token
        assert await max_bot_rq.get_max_bot_connection(5) is None

        class SubscriptionError(Exception):
            pass

        async def fail_subscription(_):
            raise SubscriptionError()

        with pytest.raises(SubscriptionError):
            await save(3, 10, 5000000000, subscribe=fail_subscription)
        assert await max_bot_rq.get_max_bot_connection(3) is None

        created = await save(3, 10, 5000000000)
        assert created.bot_id == 3
        assert created.token_enc != b"initial-token"
        assert created.webhook_secret_enc != b"secret"
        assert crypto.decrypt(created.webhook_secret_enc) == "secret"

        with pytest.raises(max_bot_rq.MaxBotConnectionConflict):
            await save(2, 20, 5000000000)
        with pytest.raises(max_bot_rq.MaxBotConnectionConflict):
            await save(3, 10, 6000000000)
        assert await max_bot_rq.get_max_bot_connection(2) is None
        assert crypto.decrypt((await max_bot_rq.get_max_bot_connection(3)).token_enc) == "initial-token"

        await save(3, 10, 5000000000, token="rotated-token")
        connection = await max_bot_rq.get_max_bot_connection_by_max_id(5000000000)
        assert connection.bot_id == 3
        assert crypto.decrypt(connection.token_enc) == "rotated-token"

        async with engine.begin() as connection:
            assert await connection.scalar(text("SELECT tg_bot_id FROM bots WHERE id = 1")) == 7000000000
            assert await connection.scalar(text("SELECT platform FROM bots WHERE id = 1")) == "telegram"
            assert await connection.scalar(text("SELECT platform FROM bots WHERE id = 3")) == "max"
            await connection.execute(text("DELETE FROM bots WHERE id = 3"))
        assert await max_bot_rq.get_max_bot_connection(3) is None

        async with engine.begin() as connection:
            await connection.run_sync(run_migration, platform_migration.downgrade)
            await connection.run_sync(run_migration, migration.downgrade)
            assert await connection.run_sync(lambda conn: inspect(conn).get_table_names()) == ["bots"]
    finally:
        await engine.dispose()
