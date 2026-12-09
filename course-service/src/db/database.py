"""Одна SQL-транзакция на вызов сценария."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm.exc import StaleDataError

from src.application.ports import Repositories
from src.core.config import UserSettings
from src.core.errors import conflict
from src.db.catalog import Assignments, Courses, Enrollments, Users
from src.db.events import Inbox, Outbox, Replays
from src.db.models import User
from src.db.submissions import Reviews, Submissions


def enable_foreign_keys(connection: Any, _record: object) -> None:
    """SQLite по умолчанию не проверяет внешние ключи."""
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


class SqlDatabase:
    """Создаёт сессию на каждую транзакцию, общий пул живёт до остановки API."""

    def __init__(self, url: str) -> None:
        self.engine = create_async_engine(url)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine.sync_engine, "connect", enable_foreign_keys)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[AsyncSession]:
        try:
            async with self.sessions.begin() as session:
                if self.engine.dialect.name == "sqlite":
                    # Бронируем запись до проверки ключа и подсчёта попыток.
                    await session.execute(text("BEGIN IMMEDIATE"))
                yield session
        except (IntegrityError, StaleDataError) as exc:
            raise conflict("DATA_CONFLICT", "Конфликт при сохранении данных") from exc

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[Repositories]:
        """Сохранить изменения всех репозиториев вместе или откатить их."""
        async with self._transaction() as session:
            yield Repositories(
                users=Users(session),
                courses=Courses(session),
                enrollments=Enrollments(session),
                assignments=Assignments(session),
                submissions=Submissions(session),
                reviews=Reviews(session),
                replays=Replays(session),
                outbox=Outbox(session),
                inbox=Inbox(session),
            )

    async def seed(self, users: dict[UUID, UserSettings]) -> None:
        """Обновить справочник при запуске, сохранив связи с курсами."""
        async with self._transaction() as session:
            for user_id, user in users.items():
                await session.merge(User(id=user_id, **user.model_dump()))

    async def close(self) -> None:
        """Закрыть пул соединений."""
        await self.engine.dispose()
