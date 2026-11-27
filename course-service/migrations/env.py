"""Схема и адрес базы для Alembic."""

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from src.core.config import get_settings
from src.db.models import Base, UtcTime

url = get_settings().database_url
if not url:
    raise RuntimeError("Для миграций задайте DATABASE_URL в .env")


def render_item(kind, obj, _context):
    if kind == "type" and isinstance(obj, UtcTime):
        return "sa.DateTime()"
    return False


def migrate(connection: Connection | None = None) -> None:
    context.configure(
        connection=connection,
        url=url,
        target_metadata=Base.metadata,
        render_item=render_item,
        literal_binds=connection is None,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    migrate()
else:
    asyncio.run(run_online())
